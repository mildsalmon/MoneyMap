"""Read-only previews. Confirmation freezes a copy and consumes the chosen aliases."""

import calendar
import hashlib
import json
from collections import defaultdict
from datetime import date
from itertools import zip_longest

from moneymap.domain.commitment import TITLE_LIMIT
from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.scenario import ACTUAL_SCENARIO_ID

from .installments import list_plans
from .krw_reporting import KRW_TRANSACTION
from .rules import SqliteRecurringRuleRepository

OUTFLOW_ACCOUNTS = """
    SELECT a.id FROM accounts a
    WHERE a.type IN ('asset','liability') AND a.currency='KRW' AND a.is_system=0
      AND a.archived=0 AND a.is_placeholder=0
      AND NOT EXISTS (SELECT 1 FROM accounts child WHERE child.parent_id=a.id)
"""


def candidates(conn, month):
    year, number = map(int, month.split("-"))
    if not year:
        raise DomainValidationError("조회 연도를 확인하세요")
    start = date(year, number, 1)
    end = date(year, number, calendar.monthrange(year, number)[1])
    used = {row[0] for row in conn.execute("SELECT occurrence_key FROM commitment_sources")}
    buckets = defaultdict(lambda: defaultdict(list))
    bills = defaultdict(int)
    card_dates = set()

    def add(kind, source, day, title, amount, debit, credit, leg=None, *, policy="match"):
        key = f"{kind}/{source}" + (f"/{day}" if kind == "recurring_rule" else "")
        if leg is not None:
            key += f"/{leg}"
        if kind == "recurring_rule":
            bills[day, credit, debit] += amount
            card_dates.add((day, debit))
        if key in used or not 0 < amount < 2**63:
            return
        buckets[day, credit, debit, amount, policy][kind].append(
            dict(
                key=key,
                kind=kind,
                source_id=str(source),
                due_date=day,
                title=title.strip()[:TITLE_LIMIT].rstrip() or f"일정 #{source}",
                amount=str(amount),
                account_id=credit,
                to_account_id=debit,
            )
        )

    accounts = {r[0] for r in conn.execute(OUTFLOW_ACCOUNTS)}
    # A materialized rule owns the historical amount, account pair and date.
    # Current rules may since have changed schedule, accounts or description.
    generated = set()
    for txn in conn.execute(
        f"""SELECT t.source_rule_id,t.date,t.description,c.account_id credit,d.account_id debit,c.amount
            FROM transactions t
            JOIN postings c ON c.txn_id=t.id AND c.amount<0
            JOIN postings d ON d.txn_id=t.id AND d.amount>0
            WHERE t.scenario_id=? AND t.posted=1 AND t.source_rule_id IS NOT NULL
              AND t.date BETWEEN ? AND ? AND {KRW_TRANSACTION}
            ORDER BY t.id""",
        (ACTUAL_SCENARIO_ID, start.isoformat(), end.isoformat()),
    ):
        occurrence = txn["source_rule_id"], txn["date"]
        if occurrence not in generated and txn["credit"] in accounts:
            add(
                "recurring_rule", *occurrence, txn["description"], -txn["amount"], txn["debit"], txn["credit"]
            )
        generated.add(occurrence)

    rules = SqliteRecurringRuleRepository(conn).find_by_scenario(ACTUAL_SCENARIO_ID, krw_only=True)
    for rule in rules:
        if rule.from_account_id in accounts:
            days = rule.schedule.occurrences(max(start, rule.start_date), min(end, rule.end_date or end))
            try:
                for day in days:
                    if (rule.last_materialized and day <= rule.last_materialized) or (
                        rule.id,
                        day.isoformat(),
                    ) in generated:
                        continue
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
    # list_plans checks signatures and capacity across all purchases. Also
    # check the actual historical bills, which may differ from today's rules.
    plans = list_plans(conn)["plans"]
    included = defaultdict(int)
    for plan in plans:
        if plan["projection_mode"] == "included":
            for row in plan["installments"]:
                included[row["due_date"], plan["cash_account_id"], plan["card_account_id"]] += row[
                    "unpaid_total"
                ]

    for plan in plans:
        cash, card = plan["cash_account_id"], plan["card_account_id"]
        mode = plan["projection_mode"]
        for row in plan["installments"]:
            day, amount = row["due_date"], row["unpaid_total"]
            if day[:7] != month or not amount or cash not in accounts:
                continue
            pair = day, cash, card
            policy = "match"
            if not plan["needs_projection_decision"] and mode == "separate":
                policy = "separate"
            elif (
                mode == "included" and not plan["needs_projection_decision"] and included[pair] <= bills[pair]
            ):
                continue
            elif (day, card) in card_dates or mode == "included":
                # Exact, undecided pairs can be resolved here. Partial, stale or
                # shared bills require the installment screen's explicit decision.
                matches = buckets[day, cash, card, amount, "match"]
                if (
                    mode != "pending"
                    or included[pair]
                    or len(matches["recurring_rule"]) <= len(matches["installment"])
                ):
                    policy = "hold"
            add("installment", row["id"], day, plan["description"], amount, card, cash, policy=policy)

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
    for (*_, policy), kinds in buckets.items():
        # One occurrence of each kind at most. Equal independent purchases survive.
        for group in zip_longest(*kinds.values()):
            options = [item for item in group if item]
            token = hashlib.sha256(json.dumps([policy, options], sort_keys=True).encode()).hexdigest()
            result.append(
                dict(
                    options=options,
                    token=token,
                    status="pending_duplicate" if policy == "hold" or len(options) > 1 else "available",
                    needs_projection_decision=policy == "hold",
                )
            )
    return sorted(result, key=lambda g: g["options"][0]["due_date"])


def select_source(conn, command):
    group = next((g for g in candidates(conn, command.month) if g["token"] == command.token), None)
    if group and group["needs_projection_decision"]:
        raise DomainConflictError("할부 관리에서 카드 청구액에 포함할지 먼저 결정하세요")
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
