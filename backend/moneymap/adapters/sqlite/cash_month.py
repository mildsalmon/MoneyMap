"""Monthly cash reconciliation. The caller owns the read snapshot."""

from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, timedelta

from moneymap.app_services.scenarios import get_scenario
from moneymap.domain.cash_month import (
    CashSources,
    cash_month,
    match_planned_legs,
    projected_changes,
    settlements,
)
from moneymap.domain.errors import DomainValidationError
from moneymap.domain.projection import expand_events

from .commitment_sources import candidates
from .krw_reporting import KRW_TRANSACTION
from .projection import ProjectionInputReader
from .reporting import SqliteLedgerQueries
from .scenarios import ScenarioWriter


def _ledger(conn, first, through, selected):
    balances = (
        SqliteLedgerQueries(conn).actual_krw_balances(
            min(through, first - timedelta(days=1))
        )
        if first > date.min
        else {}
    )
    actual = defaultdict(int)
    placeholders = ",".join("?" for _ in selected)
    for stamp, amount in conn.execute(
        f"""SELECT t.date,p.amount FROM transactions t
            JOIN postings p ON p.txn_id=t.id WHERE t.posted=1 AND t.scenario_id=1
            AND p.account_id IN ({placeholders}) AND t.date BETWEEN ? AND ? AND {KRW_TRANSACTION}""",
        (*selected, first.isoformat(), through.isoformat()),
    ):
        actual[date.fromisoformat(stamp).day] += amount
    return sum(balances.get(account, 0) for account in selected), actual


def _unsettled(conn, as_of):
    generated, explicit = Counter(), Counter()
    for key, txn, account, amount in conn.execute(
        f"""SELECT o.commitment_id,t.id,p.account_id,p.amount FROM allocation_occurrences o
        JOIN transactions t ON t.id=o.transaction_id JOIN postings p ON p.txn_id=t.id
        JOIN accounts a ON a.id=p.account_id WHERE t.scenario_id=1 AND t.posted=1
        AND t.date<=? AND p.amount<0 AND a.type='asset' AND {KRW_TRANSACTION}""",
        (as_of,),
    ):
        generated[key, txn, account] -= amount
    for key, txn, account, amount in conn.execute(
        """SELECT l.commitment_id,t.id,p.account_id,l.allocated_amount FROM commitment_allocations l
        JOIN postings p ON p.id=l.live_posting_id AND p.txn_id=l.transaction_id
        JOIN accounts a ON a.id=p.account_id JOIN transactions t ON t.id=p.txn_id
        WHERE t.edit_version=l.transaction_version AND t.posted=1 AND t.scenario_id=1
        AND t.date<=? AND a.type='asset' AND p.amount<0""",
        (as_of,),
    ):
        explicit[key, txn, account] += amount
    installments = Counter()
    for key, txn, account, principal, interest, fee in conn.execute(
        """SELECT s.commitment_id,a.transaction_id,p.cash_account_id,a.amount,a.interest,a.fee
        FROM commitment_sources s JOIN installments i ON i.id=s.installment_id
        JOIN installment_plans p ON p.id=i.plan_id JOIN installment_allocations a ON a.installment_id=i.id
        JOIN transactions t ON t.id=a.transaction_id WHERE t.posted=1 AND t.scenario_id=1
        AND t.date<=? AND a.kind IN ('payment','billed_payment')""",
        (as_of,),
    ):
        installments[key, txn, account] += principal + interest + fee
    credits = generated | explicit | installments
    for key, txn, account, amount in conn.execute(
        """SELECT b.commitment_id,b.transaction_id,b.account_id,b.amount FROM allocation_prior_payments b
        JOIN accounts a ON a.id=b.account_id WHERE a.type='asset'"""
    ):
        credits[key, txn, account] -= amount
    paid = Counter()
    for (key, _, _), amount in credits.items():
        paid[key] += amount
    for row in conn.execute("SELECT * FROM commitments ORDER BY due_date,id"):
        remaining = row["amount"] - paid[row["id"]]
        if remaining > 0:
            yield dict(row, amount=remaining)


def cash_month_report(
    conn, scenario_id: int, month: str, as_of_date: date, account_ids: list[int]
):
    if not conn.in_transaction:
        raise RuntimeError("Cash month requires a read snapshot")
    if month.startswith("0000") or month == "9999-12":
        raise DomainValidationError("조회 월을 확인하세요")
    first = date.fromisoformat(month + "-01")
    last = first.replace(day=monthrange(first.year, first.month)[1])
    selected = set(account_ids)
    accounts = [
        dict(row)
        for row in conn.execute("""
        WITH RECURSIVE paths(id, path) AS (
            SELECT id,name FROM accounts WHERE parent_id IS NULL
            UNION ALL SELECT a.id,paths.path || ' / ' || a.name FROM accounts a JOIN paths ON paths.id=a.parent_id
        )
        SELECT a.id,a.name,paths.path FROM accounts a JOIN paths ON paths.id=a.id
        WHERE type='asset' AND currency='KRW'
        AND archived=0 AND is_system=0 AND is_placeholder=0
        AND NOT EXISTS (SELECT 1 FROM accounts child WHERE child.parent_id=a.id)
        ORDER BY position,a.id""")
    ]
    if selected.difference(row["id"] for row in accounts):
        raise DomainValidationError("사용 중인 원화 자산 말단 계정만 선택하세요")
    repo = ScenarioWriter(conn)
    scenario = get_scenario(repo, scenario_id)
    parent = scenario.base_scenario_id
    context = dict(
        scenario_name=scenario.name,
        baseline_name=get_scenario(repo, parent).name
        if parent and parent != 1
        else "실제 장부",
        accounts=accounts,
        scenario_id=scenario_id,
        month=month,
        as_of_date=as_of_date.isoformat(),
        account_ids=sorted(selected),
    )
    if not selected:
        return dict(
            **context,
            opening_balance=None,
            scenario_opening_balance=None,
            days=[],
            baseline=None,
            scenario=None,
            overdue_unsettled=[],
            unscheduled_settlement=[],
            unassigned=[],
            warnings=[],
        )
    opening, actual = _ledger(conn, first, min(last, as_of_date), selected)
    events, warnings = cash_month_events(conn, scenario_id, as_of_date, last, selected)
    return (
        context
        | warnings
        | cash_month(first, as_of_date, opening, actual=actual, events=events)
    )


def _sources(conn, selected):
    sources = CashSources()
    planned, postings = defaultdict(list), defaultdict(list)
    for row in conn.execute("""SELECT s.*,c.account_id,c.amount,c.title FROM commitment_sources s
        JOIN commitments c ON c.id=s.commitment_id ORDER BY s.occurrence_key"""):
        key = row["commitment_id"]
        sources.aliases.setdefault(key, []).append(row["occurrence_key"])
        sources.destinations[key] = row["to_account_id"]
        if row["planned_id"] is not None:
            planned[row["planned_id"]].append(row)
        else:
            sources.consumed.add(row["occurrence_key"])
        if row["installment_id"] is not None:
            sources.installments.add(row["installment_id"])
    for (
        txn,
        account,
        amount,
    ) in conn.execute("""SELECT txn_id,account_id,amount FROM postings
        WHERE txn_id IN (SELECT planned_id FROM commitment_sources WHERE planned_id IS NOT NULL) ORDER BY id"""):
        postings[txn].append((account, amount))
    for txn, rows in planned.items():
        matched = match_planned_legs(postings[txn], rows)
        if matched is None:
            sources.consumed.add(f"planned/{txn}")
            sources.held.update(row["commitment_id"] for row in rows)
            if any(account in selected for account, _ in postings[txn]) or any(
                row["account_id"] in selected for row in rows
            ):
                sources.warnings.append(
                    f"{rows[0]['title']}: 예정 거래의 분개 연결을 확인하세요. 잔액 반영을 보류했습니다."
                )
            continue
        legs, debits = matched
        for leg, key in legs.items():
            sources.consumed.add(f"planned/{txn}/{leg}")
            if len(debits) > 1:
                sources.splits[key] = debits
    return sources


def _hold_duplicates(conn, events, selected, sources, as_of):
    planned = {event.id for event in events if event.kind == "planned_transaction"}
    installments = {event.id for event in events if event.kind == "installment"}
    months = {
        event.date.isoformat()[:7]
        for event in events
        if event.kind == "planned_transaction"
    }
    for month in sorted(months):
        for group in candidates(conn, month, as_of=as_of):
            if group["status"] != "pending_duplicate":
                continue
            options = group["options"]
            for item in options:
                if item["kind"] != "planned" or int(item["source_id"]) not in planned:
                    continue
                if {item["account_id"], item["to_account_id"]}.isdisjoint(selected):
                    continue
                if any(
                    option["kind"] == "recurring_rule"
                    or (
                        option["kind"] == "installment"
                        and int(option["source_id"]) in installments
                    )
                    for option in options
                ):
                    sources.consumed.add(item["key"])
                    sources.warnings.append(
                        f"{item['due_date']} · {item['title']}: 중복 후보라 예정 거래 반영을 보류했습니다. 월별 일정에서 확인하세요."
                    )


def cash_month_events(conn, scenario_id, as_of_date, through, selected):
    """Return signed, replaceable cash events and notices within the caller's snapshot."""
    if not conn.in_transaction:
        raise RuntimeError("Cash month requires a read snapshot")
    selected = set(selected)
    sources = _sources(conn, selected)
    inputs = ProjectionInputReader(conn).read(
        scenario_id,
        cash_as_of=as_of_date,
        cash_accounts=selected,
        excluded_installments=sources.installments,
    )
    sources.warnings.extend(inputs.installment_warnings)
    for rule in inputs.actual_rules:
        if rule.last_materialized and rule.last_materialized >= as_of_date:
            sources.consumed.add(f"recurring_rule/{rule.id}/{as_of_date}")
    events = expand_events(inputs, as_of_date, through) if as_of_date <= through else ()
    _hold_duplicates(conn, events, selected, sources, as_of_date)
    confirmed, warnings, bills = settlements(
        _unsettled(conn, as_of_date.isoformat()),
        through.isoformat(),
        as_of_date.isoformat(),
        selected,
        sources,
    )
    confirmed.extend(projected_changes(events, selected, sources.consumed, bills))
    return sorted(confirmed, key=lambda event: event.date), warnings
