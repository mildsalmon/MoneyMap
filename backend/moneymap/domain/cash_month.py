"""Daily cash closes in whole won. Inputs are signed changes by day of month."""

from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from .projection import cash_shortage


@dataclass
class CashSources:
    consumed: set[str] = field(default_factory=set)
    aliases: dict[int, list[str]] = field(default_factory=dict)
    destinations: dict[int, int | None] = field(default_factory=dict)
    splits: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    installments: set[int] = field(default_factory=set)
    held: set[int] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CashEvent:
    date: date
    source_key: str
    confirmed: int = 0
    forecast: int = 0
    assumptions: int = 0
    aliases: tuple[str, ...] = ()


def match_planned_legs(postings, sources):
    """Rebind confirmed legs after an edit without trusting the old posting order."""
    debits = [(account, value) for account, value in postings if value > 0]
    credits = [(account, -value) for account, value in postings if value < 0]
    if len(debits) > 1 and len(credits) > 1:
        return None
    target = debits[0][0] if len(debits) == 1 else None
    matches = {}
    for source in sources:
        legs = [
            index
            for index, pair in enumerate(credits, 1)
            if index not in matches and pair == (source["account_id"], source["amount"])
        ]
        if len(legs) != 1 or source["to_account_id"] != target:
            return None
        matches[legs[0]] = source["commitment_id"]
    return matches, debits


def _planned_delta(event, selected, consumed):
    debits = [account for account, amount in event.postings if amount > 0]
    credits = ((account, amount) for account, amount in event.postings if amount < 0)
    delta = sum(amount for account, amount in event.postings if account in selected)
    for leg, (account, amount) in enumerate(credits, 1):
        if f"planned/{event.id}/{leg}" not in consumed:
            continue
        if len(debits) > 1:
            return 0
        if account in selected:
            delta -= amount
        if len(debits) == 1 and debits[0] in selected:
            delta += amount
    return delta


def projected_changes(events, selected, consumed, confirmed_bills):
    bills = Counter()
    for event in events:
        if event.kind == "installment" and event.postings[0][0] in selected:
            (bank, amount), (card, _) = event.postings[:2]
            bills[event.date, bank, card] -= amount
    bills.update(confirmed_bills)

    def net(postings):
        return sum(value for account, value in postings if account in selected)

    for event in sorted(events, key=lambda item: item.origin == "scenario"):
        if event.kind == "installment":
            amount = net(event.postings)
            if amount:
                yield CashEvent(event.date, f"installment/{event.id}", forecast=amount)
            continue
        if event.kind == "planned_transaction":
            key = f"planned/{event.id}"
            if key in consumed:
                continue
            amount = _planned_delta(event, selected, consumed)
        else:
            key = f"recurring_rule/{event.id}/{event.date}"
            if key in consumed:
                continue
            amount = net(event.postings)
            if event.origin != "actual" and amount < 0:
                pair = event.date, event.postings[0][0], event.postings[1][0]
                covered = min(-amount, bills[pair])
                bills[pair] -= covered
                amount += covered
        if not amount:
            continue
        if event.origin == "scenario":
            yield CashEvent(event.date, key, assumptions=amount)
        else:
            yield CashEvent(event.date, key, forecast=amount)


def settlements(records, through, as_of, selected, sources):
    changes = []
    bills = Counter()
    warnings = dict(
        overdue_unsettled=[],
        unscheduled_settlement=[],
        unassigned=[],
        warnings=list(sources.warnings),
    )
    for record in records:
        key = record["id"]
        if key in sources.held:
            continue
        source = record["account_id"]
        target = sources.destinations.get(key)
        remaining = record["amount"]
        delta = (int(target in selected) - int(source in selected)) * remaining
        if key in sources.splits:
            debits = sources.splits[key]
            if remaining != sum(amount for _, amount in debits):
                if source in selected or any(
                    account in selected for account, _ in debits
                ):
                    warnings["warnings"].append(
                        f"{record['title']}: 부분 결제의 입금 분개를 확인하세요."
                    )
                continue
            delta += sum(amount for account, amount in debits if account in selected)
        if source is not None and not delta:
            continue
        day = record["settlement_date"]
        item = dict(
            id=record["id"],
            title=record["title"],
            due_date=record["due_date"],
            settlement_date=day,
            amount=str(remaining),
        )
        if not day:
            warnings["unscheduled_settlement"].append(item)
        elif day < as_of:
            warnings["overdue_unsettled"].append(item)
        elif day <= through:
            if source is None:
                warnings["unassigned"].append(item)
            else:
                aliases = tuple(sources.aliases.get(key, ()))
                if any(alias.startswith("installment/") for alias in aliases):
                    bills[date.fromisoformat(day), source, target] += remaining
                changes.append(
                    CashEvent(
                        date.fromisoformat(day),
                        f"commitment/{record['id']}",
                        confirmed=delta,
                        aliases=aliases,
                    )
                )
    return changes, warnings, bills


def _summary(points):
    shortage = cash_shortage(points, {})
    return {
        "closing_balance": str(points[-1]["balance"]),
        "first_shortage_date": shortage["first_shortage"]["start"]
        if shortage
        else None,
        "maximum_shortage": str(
            -shortage["maximum_shortage"]["balance"] if shortage else 0
        ),
    }


def cash_month(
    first: date,
    as_of: date,
    opening: int,
    *,
    actual: dict[int, int],
    events: list[CashEvent],
):
    baseline = comparison = opening
    confirmed, forecast, assumptions = Counter(), Counter(), Counter()
    for event in events:
        if event.date < as_of:
            continue
        if event.date < first:
            baseline += event.confirmed + event.forecast
            comparison += event.confirmed + event.forecast + event.assumptions
        elif event.date.replace(day=1) == first:
            confirmed[event.date.day] += event.confirmed
            forecast[event.date.day] += event.forecast
            assumptions[event.date.day] += event.assumptions
    opening, scenario_opening = baseline, comparison
    base_points, scenario_points, days = [], [], []
    for number in range(1, monthrange(first.year, first.month)[1] + 1):
        day = first.replace(day=number)
        posted = actual.get(number, 0) if day <= as_of else 0
        settlement = confirmed.get(number, 0) if day >= as_of else 0
        expected = forecast.get(number, 0) if day >= as_of else 0
        extra = assumptions.get(number, 0) if day >= as_of else 0
        baseline += posted
        actual_close = str(baseline) if day <= as_of else None
        baseline += settlement + expected
        comparison += posted + settlement + expected + extra
        stamp = day.isoformat()
        base_points.append(dict(date=stamp, balance=baseline))
        scenario_points.append(dict(date=stamp, balance=comparison))
        days.append(
            dict(
                date=stamp,
                actual=str(posted),
                actual_close=actual_close,
                today_unsettled=str(settlement + expected + extra)
                if day == as_of
                else None,
                confirmed=str(settlement),
                forecast=str(expected),
                assumptions=str(extra),
                baseline_balance=str(baseline),
                balance=str(comparison),
            )
        )
    return dict(
        opening_balance=str(opening),
        scenario_opening_balance=str(scenario_opening),
        days=days,
        baseline=_summary(base_points),
        scenario=_summary(scenario_points),
    )
