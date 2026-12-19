"""Daily cash closes in whole won. Inputs are signed changes by day of month."""

from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from .projection import cash_shortage


@dataclass(frozen=True)
class HeldPlan:
    commitment_held: bool
    transaction: int
    occurrence: date
    settlement: date | None
    postings: tuple[tuple[int, int], ...]


@dataclass
class CashSources:
    consumed: set[str] = field(default_factory=set)
    aliases: dict[int, list[str]] = field(default_factory=dict)
    destinations: dict[int, int | None] = field(default_factory=dict)
    splits: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    automatic_splits: dict[int, tuple[int, list[tuple[int, int]]]] = field(
        default_factory=dict
    )
    installments: set[int] = field(default_factory=set)
    held_plans: dict[int, HeldPlan] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    alias_warnings: dict[int, str] = field(default_factory=dict)

    def holds_commitment(self, key: int) -> bool:
        plan = self.held_plans.get(key)
        return plan is not None and plan.commitment_held


@dataclass(frozen=True)
class CashEvent:
    date: date
    source_key: str
    confirmed: int = 0
    forecast: int = 0
    assumptions: int = 0
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlannedIdentity:
    account: int
    amount: int
    postings: tuple[tuple[int, int], ...]

    @property
    def credit(self):
        return self.account, -self.amount

    def matches_destination(self, target, debits):
        if target is not None:
            return len(debits) == 1 and debits[0][0] == target
        original = [pair for pair in self.postings if pair[1] > 0]
        return len(original) > 1 and sorted(debits) == original

    def independent_credits(self, counts, unclaimed):
        original = Counter(self.postings)
        return {
            pair
            for pair, count in counts.items()
            if pair != self.credit
            and count == original[pair] == 1
            and not (pair[1] == -self.amount and unclaimed[pair[1]] > 1)
        }


def bind_planned_legs(txn, postings, rows, sources, selected):
    """Rebind confirmed legs after an edit without trusting the old posting order."""
    debits = [(account, value) for account, value in postings if value > 0]
    credits = [pair for pair in postings if pair[1] < 0]
    ambiguous = len(debits) > 1 and len(credits) > 1
    target = debits[0][0] if len(debits) == 1 else None
    claims = Counter(row["identity"].credit for row in rows if row["identity"])
    counts = Counter(credits)
    matched, unresolved = set(), []
    for source in rows:
        key = source["commitment_id"]
        identity = source["identity"]
        if (
            identity
            and not ambiguous
            and counts[identity.credit] == claims[identity.credit] == 1
            and (not identity.postings or identity.postings.count(identity.credit) == 1)
            and source["planned_date"] == source["occurrence_date"]
            and identity.matches_destination(source["to_account_id"], debits)
        ):
            matched.add(identity.credit)
            alias = f"planned/{txn}/{credits.index(identity.credit) + 1}"
            sources.aliases[key].append(alias)
            sources.consumed.add(alias)
            if len(debits) > 1 and source["source_kind"] == "planned":
                sources.splits[key] = debits
        else:
            unresolved.append(source)

    unclaimed = Counter(pair[1] for pair in credits if pair not in matched)
    for source in unresolved:
        key = source["commitment_id"]
        identity = source["identity"]
        # A surviving primary source keeps its cash event. The unresolved
        # alias still matters when deciding whether that event can be replaced.
        sources.held_plans[key] = HeldPlan(
            commitment_held=not any(
                alias.startswith(source["source_kind"] + "/")
                for alias in sources.aliases[key]
            ),
            transaction=txn,
            occurrence=date.fromisoformat(source["occurrence_date"]),
            settlement=date.fromisoformat(source["settlement_date"])
            if source["settlement_date"]
            else None,
            postings=identity.postings if identity else (),
        )
        affected = {source["account_id"], source["to_account_id"], target}
        if identity:
            affected.add(identity.account)
            affected.update(
                account for account, amount in identity.postings if amount > 0
            )
        if target is None:
            sources.consumed.add(f"planned/{txn}")
            affected.update(account for account, _ in postings)
        else:
            safe = matched
            if (
                identity
                and target == source["to_account_id"]
                and source["planned_date"] == source["occurrence_date"]
            ):
                safe = matched | identity.independent_credits(counts, unclaimed)
            for leg, pair in enumerate(credits, 1):
                if pair in safe:
                    continue
                sources.consumed.add(f"planned/{txn}/{leg}")
                affected.add(pair[0])
        if not affected.isdisjoint(selected):
            message = f"{source['title']}: 예정 거래의 출금 계정과 원본 분개, 입금 배분을 확인하세요. 구분할 수 없는 분개 반영을 보류했습니다."
            if sources.holds_commitment(key):
                sources.warnings.append(message)
            else:
                sources.alias_warnings[txn] = message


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


def projection_key(event):
    if event.kind == "rule":
        return f"recurring_rule/{event.id}/{event.date}"
    if event.kind == "planned_transaction":
        return f"planned/{event.id}"
    return f"installment/{event.id}"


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
        key = projection_key(event)
        if event.kind == "installment":
            amount = net(event.postings)
            if amount:
                yield CashEvent(event.date, key, forecast=amount)
            continue
        if key in consumed:
            continue
        if event.kind == "planned_transaction":
            amount = _planned_delta(event, selected, consumed)
        else:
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
        scheduled=[],
        overdue_unsettled=[],
        unscheduled_settlement=[],
        unassigned=[],
        warnings=list(sources.warnings),
    )
    for record in records:
        key = record["id"]
        if sources.holds_commitment(key):
            continue
        source = record["account_id"]
        target = sources.destinations.get(key)
        remaining = record["amount"]
        aliases = tuple(sources.aliases.get(key, ()))
        if record["source_kind"] == "planned" and not any(
            alias.startswith("planned/") for alias in aliases
        ):
            if source is None or source in selected or target in selected:
                warnings["warnings"].append(
                    f"{record['title']}: 선택한 예정 거래가 없어 결제 반영을 보류했습니다. 출처를 확인하세요."
                )
            continue
        if record["review"]:
            if not (record["review"] | {source, target}).isdisjoint(selected):
                warnings["warnings"].append(
                    f"{record['title']} {remaining}원: 자동 기장의 상대 계정을 확인하세요. 결제 반영을 보류했습니다."
                )
            continue
        if (
            record["source_kind"] != "manual"
            and target is None
            and key not in sources.splits
        ):
            if source in selected or source is None:
                warnings["warnings"].append(
                    f"{record['title']}: 출처와 입금 계정을 확인하세요. 결제 반영을 보류했습니다."
                )
            continue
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
                if day[:7] == through[:7]:
                    warnings["scheduled"].append(item)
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


def cash_summary(points):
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
        settlement = confirmed[number]
        expected = forecast[number]
        extra = assumptions[number]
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
        baseline=cash_summary(base_points),
        scenario=cash_summary(scenario_points),
    )
