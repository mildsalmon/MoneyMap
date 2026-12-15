"""Daily cash closes in whole won. Inputs are signed changes by day of month."""

from calendar import monthrange
from collections import defaultdict
from datetime import date

from .commitment import stage_totals
from .projection import cash_shortage


def _planned_delta(event, selected, consumed):
    debits = [account for account, amount in event.postings if amount > 0]
    credits = ((account, amount) for account, amount in event.postings if amount < 0)
    delta = sum(amount for account, amount in event.postings if account in selected)
    for leg, (account, amount) in enumerate(credits, 1):
        if f"planned/{event.id}/{leg}" not in consumed:
            continue
        if account in selected:
            delta -= amount
        if len(debits) == 1 and debits[0] in selected:
            delta += amount
    return delta


def projected_changes(events, selected, consumed):
    forecast, assumptions = defaultdict(int), defaultdict(int)

    def net(postings):
        return sum(value for account, value in postings if account in selected)

    for event in events:
        day = event.date.day
        if event.kind == "planned_transaction":
            assumptions[day] += _planned_delta(event, selected, consumed)
        elif event.kind == "installment":
            amount = net(event.postings)
            forecast[day] += amount
            if event.scenario_postings is not None:
                assumptions[day] += net(event.scenario_postings) - amount
        elif f"recurring_rule/{event.id}/{event.date}" not in consumed:
            target = forecast if event.origin == "actual" else assumptions
            target[day] += net(event.postings)
    return forecast, assumptions


def settlements(records, month, as_of, selected, destinations):
    changes = defaultdict(int)
    warnings = dict(overdue_unsettled=[], unscheduled_settlement=[], unassigned=[])
    for record in records:
        source = record["account_id"]
        target = destinations.get(record["id"])
        direction = int(target in selected) - int(source in selected)
        if source is not None and not direction:
            continue
        links = [
            link for link in record["allocations"] if link["allocated_date"] <= as_of
        ]
        remaining = int(record["amount"]) - stage_totals(links)["settlement"]
        if remaining <= 0:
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
        elif day[:7] == month:
            if source is None:
                warnings["unassigned"].append(item)
            else:
                changes[int(day[-2:])] += direction * remaining
    return changes, warnings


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
    confirmed: dict[int, int],
    forecast: dict[int, int],
    assumptions: dict[int, int],
):
    baseline = comparison = opening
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
        days=days,
        baseline=_summary(base_points),
        scenario=_summary(scenario_points),
    )
