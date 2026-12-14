"""Read-only previews. Confirmation freezes a copy and consumes the chosen aliases."""

import calendar
import hashlib
import json
from collections import defaultdict
from datetime import date
from itertools import zip_longest

from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.scenario import ACTUAL_SCENARIO_ID

from .installments import read_plans
from .krw_reporting import KRW_TRANSACTION
from .rules import SqliteRecurringRuleRepository


def candidates(conn, month):
    year, number = map(int, month.split("-"))
    if not year:
        raise DomainValidationError("조회 연도를 확인하세요")
    start = date(year, number, 1)
    end = date(year, number, calendar.monthrange(year, number)[1])
    used = {row[0] for row in conn.execute("SELECT occurrence_key FROM commitment_sources")}
    buckets = defaultdict(lambda: defaultdict(list))

    def add(kind, source, day, title, amount, debit, credit, leg=None):
        key = f"{kind}/{source}" + (f"/{day}" if kind == "recurring_rule" else "")
        if leg is not None:
            key += f"/{leg}"
        if key in used or not 0 < amount < 2**63:
            return
        buckets[day, credit, debit, amount][kind].append(
            dict(
                key=key,
                kind=kind,
                source_id=str(source),
                due_date=day,
                title=title or f"일정 #{source}",
                amount=str(amount),
                account_id=credit,
                to_account_id=debit,
            )
        )

    accounts = {
        r[0]
        for r in conn.execute(
            "SELECT id FROM accounts WHERE type IN ('asset','liability') AND currency='KRW' AND is_system=0"
        )
    }
    rules = SqliteRecurringRuleRepository(conn).find_by_scenario(ACTUAL_SCENARIO_ID, krw_only=True)
    for rule in rules:
        if rule.from_account_id in accounts:
            days = rule.schedule.occurrences(max(start, rule.start_date), min(end, rule.end_date or end))
            try:
                for day in days:
                    add(
                        "recurring_rule",
                        rule.id,
                        day.isoformat(),
                        rule.description,
                        rule.amount.amount,
                        rule.to_account_id,
                        rule.from_account_id,
                    )
            except (OverflowError, ValueError):
                # At date.max the recurrence iterator cannot advance to the next week/month.
                if end != date.max:
                    raise
    for plan in read_plans(conn):
        for row in plan["installments"]:
            if row["due_date"][:7] == month:
                add(
                    "installment",
                    row["id"],
                    row["due_date"],
                    plan["description"],
                    row["unpaid_total"],
                    plan["card_account_id"],
                    plan["cash_account_id"],
                )
    # Only explicit scenario plans. Generated rule transactions and actual installment
    # purchases/payments are already represented by their source, never a second plan.
    for row in conn.execute(
        f"""
        SELECT t.id,s.name,t.description,t.date,row_number() OVER (PARTITION BY t.id ORDER BY p.id) leg,p.account_id,p.amount,
               (SELECT CASE WHEN count(*)=1 THEN min(account_id) END FROM postings
                WHERE txn_id=t.id AND amount>0) debit
        FROM transactions t JOIN scenarios s ON s.id=t.scenario_id JOIN postings p ON p.txn_id=t.id
        WHERE t.scenario_id<>? AND s.status='active' AND t.posted=1 AND t.source_rule_id IS NULL
          AND t.date>s.fork_date AND t.date BETWEEN ? AND ? AND {KRW_TRANSACTION} AND p.amount<0
        ORDER BY t.id,p.id""",
        (ACTUAL_SCENARIO_ID, start.isoformat(), end.isoformat()),
    ):
        if row["account_id"] in accounts:
            add(
                "planned",
                row["id"],
                row["date"],
                f"{row['name']} · {row['description']}",
                -row["amount"],
                row["debit"],
                row["account_id"],
                row["leg"],
            )

    result = []
    for kinds in buckets.values():
        # One occurrence of each kind at most. Equal independent purchases survive.
        for group in zip_longest(*kinds.values()):
            options = [item for item in group if item]
            token = hashlib.sha256(json.dumps(options, sort_keys=True).encode()).hexdigest()
            result.append(
                dict(
                    options=options,
                    token=token,
                    status="pending_duplicate" if len(options) > 1 else "available",
                )
            )
    return sorted(result, key=lambda g: g["options"][0]["due_date"])


def select_source(conn, command):
    group = next((g for g in candidates(conn, command.month) if g["token"] == command.token), None)
    options = group["options"] if group else []
    item = next((option for option in options if option["key"] == command.source_key), None)
    if not item:
        raise DomainConflictError("후보가 바뀌었습니다. 목록에서 다시 선택하세요")
    target = conn.execute(
        """INSERT INTO commitments
        (source_kind,source_id,occurrence_date,title,amount,due_date,account_id,
         currency,resolution,version) VALUES(?,?,?,?,?,?,?,'KRW','confirmed',1)""",
        (
            item["kind"],
            item["source_id"],
            item["due_date"],
            item["title"],
            int(item["amount"]),
            item["due_date"],
            item["account_id"],
        ),
    ).lastrowid
    # Delete the live alias with its source so SQLite rowid reuse cannot
    # hide a new rule. The frozen commitment and receipt stay intact.
    for option in options:
        source = int(option["source_id"])
        kind = option["kind"]
        conn.execute(
            "INSERT INTO commitment_sources VALUES(?,?,?,?,?)",
            (
                option["key"],
                source if kind == "recurring_rule" else None,
                source if kind == "installment" else None,
                source if kind == "planned" else None,
                target,
            ),
        )
    return target
