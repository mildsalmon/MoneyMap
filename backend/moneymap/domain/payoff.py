"""Simulate two loan schedules from the same posted close and future cash events."""

from calendar import monthrange
from collections import Counter
from datetime import date, timedelta
from fractions import Fraction
from functools import partial
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .allocation import Amount
from .cash_month import cash_summary
from .errors import DomainValidationError
from .loan import Day
from .schedule import Schedule


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    loan_id: int = Field(gt=0, lt=2**53)
    account_ids: list[int] = Field(min_length=1)
    as_of_date: Day
    first_due: Day
    through: Day
    regular: Amount
    extra_date: Day
    extra: Amount
    basis: Literal["actual", "monthly"] = "actual"
    replace: list[str] = []
    review: str | None = None
    strategy: Literal["shorten", "reduce"] = "shorten"

    def schedule(self):
        first = date.fromisoformat(self.first_due)
        day = 31 if first.day == monthrange(first.year, first.month)[1] else first.day
        return Schedule(spec=f"monthly:{day}")

    def due_dates(self):
        first, end = map(date.fromisoformat, (self.first_due, self.through))
        start = date.fromisoformat(self.as_of_date)
        if (
            not self.as_of_date <= self.extra_date <= self.through
            or not start <= first <= end
        ):
            raise DomainValidationError(
                "추가 상환일과 첫 납부일을 비교 기간 안에서 선택하세요."
            )
        if end.year == 9999 or (end - start).days > 18263:
            raise DomainValidationError("일별 비교는 최대 50년, 9998년까지 가능합니다")
        return set(self.schedule().occurrences(first, end))


def _simulate(*, p, opening, rates, close, common, dues, paid, extra):
    start = date.fromisoformat(p.as_of_date)
    end = date.fromisoformat(p.through)
    extra_day = date.fromisoformat(p.extra_date)
    principal = opening
    points = []
    periods = {}
    period_start = start
    accrued = Fraction()
    total = 0
    rate = rates[start]
    remaining_count = None
    reserved = sum(unpaid for unpaid, _ in paid.values())
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        close += common[day]
        if day in dues:
            # [period_start, day). Floor only the completed period, even on full payoff.
            divisor = 365 if p.basis == "actual" else 12 * (day - period_start).days
            period_start = day
            if day in paid:
                # Already posted principal is in opening. Only unpaid statement amounts remain.
                unpaid, interest = paid[day]
                reserved -= unpaid
                payment = min(principal, unpaid)
            else:
                payment = min(principal, p.regular)
                if remaining_count:
                    payment = max(0, principal - reserved) // remaining_count
                    remaining_count -= 1
                interest = accrued // (100 * divisor)
            total += interest
            accrued = Fraction()
            principal -= payment
            close -= payment + interest
            periods[day.isoformat()] = (payment, interest)
        if day == extra_day and extra:
            if extra > principal:
                raise DomainValidationError(
                    "추가 원금이 정기 상환 후 잔여 원금보다 큽니다"
                )
            if p.strategy == "reduce" and p.regular:
                remaining_count = (
                    max(0, principal - reserved) + p.regular - 1
                ) // p.regular
            principal -= extra
            close -= extra
        rate = rates.get(day, rate)
        accrued += principal * rate
        points.append(dict(date=day.isoformat(), balance=close))
    return (
        dict(**cash_summary(points), interest=str(total), remaining=str(principal)),
        points,
        periods,
    )


def compare(p, loan, close, events, dues, paid, replaced):
    start = date.fromisoformat(p.as_of_date)
    try:
        rates = {
            date.fromisoformat(row["effective_date"]): Fraction(row["annual_rate"])
            for row in loan["rates"]
            if p.as_of_date < row["effective_date"] <= p.through
        }
        rates[start] = Fraction(loan["annual_rate"])
    except ValueError as exc:
        raise DomainValidationError("연이율의 자릿수를 확인하세요") from exc
    common = Counter()
    for event in events:
        common[event.date] += event.confirmed + event.forecast + event.assumptions
    simulate = partial(
        _simulate,
        p=p,
        opening=int(loan["closing_principal"]),
        rates=rates,
        close=close,
        common=common,
        dues=dues,
        paid=paid,
    )
    base, baseline_days, original = simulate(extra=0)
    plan, payoff_days, changed = simulate(extra=p.extra)
    periods = []
    for day, (principal, interest) in original.items():
        reduced, cost = changed[day]
        periods.append(
            dict(
                date=day,
                source_key=replaced.get(day),
                baseline_principal=str(principal),
                payoff_principal=str(reduced),
                baseline_interest=str(interest),
                payoff_interest=str(cost),
                saved=str(interest - cost),
            )
        )
    return dict(
        actual_close=str(close),
        baseline=base,
        payoff=plan,
        periods=periods,
        saved_interest=str(int(base["interest"]) - int(plan["interest"])),
        days=[
            dict(date=a["date"], baseline=str(a["balance"]), payoff=str(b["balance"]))
            for a, b in zip(baseline_days, payoff_days)
        ],
    )
