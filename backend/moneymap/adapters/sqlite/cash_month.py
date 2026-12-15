"""Monthly cash reconciliation. The caller owns the read snapshot."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta

from moneymap.app_services.scenarios import get_scenario
from moneymap.domain.cash_month import cash_month, projected_changes, settlements
from moneymap.domain.errors import DomainValidationError
from moneymap.domain.projection import expand_events

from .commitments import confirmed_schedules
from .krw_reporting import KRW_TRANSACTION
from .projection import ProjectionInputReader
from .reporting import SqliteLedgerQueries
from .scenarios import ScenarioWriter


def _ledger(conn, first, through, selected):
    balances = (
        SqliteLedgerQueries(conn).actual_krw_balances(first - timedelta(days=1))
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
        SELECT id,name FROM accounts a WHERE type='asset' AND currency='KRW'
        AND archived=0 AND is_system=0 AND is_placeholder=0
        AND NOT EXISTS (SELECT 1 FROM accounts child WHERE child.parent_id=a.id)
        ORDER BY position,id""")
    ]
    if selected.difference(row["id"] for row in accounts):
        raise DomainValidationError("사용 중인 원화 자산 말단 계정만 선택하세요")
    context = dict(
        accounts=accounts,
        scenario_id=scenario_id,
        month=month,
        as_of_date=as_of_date.isoformat(),
        account_ids=sorted(selected),
    )
    if not selected:
        scenario = get_scenario(ScenarioWriter(conn), scenario_id)
        return dict(
            **context,
            scenario_name=scenario.name,
            opening_balance=None,
            days=[],
            baseline=None,
            scenario=None,
            overdue_unsettled=[],
            unscheduled_settlement=[],
            unassigned=[],
        )
    consumed, destinations, installments = set(), {}, set()
    for key, commitment, destination, installment in conn.execute(
        "SELECT occurrence_key,commitment_id,to_account_id,installment_id FROM commitment_sources"
    ):
        consumed.add(key)
        destinations[commitment] = destination
        if installment is not None:
            installments.add(installment)
    inputs = ProjectionInputReader(conn).read(
        scenario_id, cash_as_of=as_of_date, excluded_installments=installments
    )
    context["scenario_name"] = inputs.scenario.name
    opening, actual = _ledger(conn, first, min(last, as_of_date), selected)
    for rule in inputs.actual_rules:
        if rule.last_materialized and rule.last_materialized >= as_of_date:
            consumed.add(f"recurring_rule/{rule.id}/{as_of_date}")
    events = expand_events(inputs, max(first, as_of_date), last)
    forecast, assumptions = projected_changes(events, selected, consumed)
    confirmed, warnings = settlements(
        confirmed_schedules(conn), month, as_of_date.isoformat(), selected, destinations
    )
    return (
        context
        | warnings
        | cash_month(
            first,
            as_of_date,
            opening,
            actual=actual,
            confirmed=confirmed,
            forecast=forecast,
            assumptions=assumptions,
        )
    )
