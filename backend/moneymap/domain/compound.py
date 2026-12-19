"""Annual portfolio projection. No ledger, price feed or scenario dependency."""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Won = Annotated[str, Field(pattern=r"^[0-9]{1,19}$")]
Percent = Annotated[str, Field(pattern=r"^-?[0-9]{1,4}(\.[0-9]{1,8})?$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Asset(Input):
    weight: Percent
    rate: Percent


class Plan(Input):
    start: Won
    annual: Won
    timing: Literal["begin", "end"]
    frequency: Literal["year", "month"]
    rebalance: bool
    assets: list[Asset] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def valid_allocation(self):
        weights = [Decimal(a.weight) for a in self.assets]
        if min(weights) < 0 or sum(weights) != 100:
            raise ValueError("자산 비중은 0% 이상이고 합계는 100%여야 합니다.")
        if any(Decimal(a.rate) < -100 for a in self.assets):
            raise ValueError("연이율은 −100% 이상으로 입력하세요.")
        return self


class Comparison(Input):
    years: int = Field(ge=1, le=100)
    a: Plan
    b: Plan


def _deposits(plan: Plan, annual: int, factor: Decimal) -> Decimal:
    if plan.frequency == "year":
        return annual * factor if plan.timing == "begin" else Decimal(annual)
    # Distribute only whole won. The twelve differences sum to exactly annual.
    total = Decimal(0)
    for month in range(1, 13):
        amount = annual * month // 12 - annual * (month - 1) // 12
        months_left = 12 - month + int(plan.timing == "begin")
        growth = factor ** (Decimal(months_left) / 12) if months_left else 1
        total += amount * growth
    return total


def _project(plan: Plan, years: int):
    weights = [Decimal(a.weight) / 100 for a in plan.assets]
    factors = [1 + Decimal(a.rate) / 100 for a in plan.assets]
    annual = int(plan.annual)
    deposits = [_deposits(plan, annual, f) * w for w, f in zip(weights, factors)]
    balances = [int(plan.start) * w for w in weights]
    for year in range(1, years + 1):
        if plan.rebalance:
            total = sum(balances)
            balances = [total * w for w in weights]
        balances = [
            balance * factor + deposit
            for balance, factor, deposit in zip(balances, factors, deposits)
        ]
        principal = int(plan.start) + year * annual
        balance = int(sum(balances).to_integral_value(rounding=ROUND_HALF_UP))
        yield dict(
            principal=str(principal),
            balance=str(balance),
            gain=str(balance - principal),
        )


def compare_plans(body: Comparison):
    with localcontext() as context:
        context.prec = 240
        return [
            dict(year=year, a=a, b=b)
            for year, (a, b) in enumerate(
                zip(_project(body.a, body.years), _project(body.b, body.years)), start=1
            )
        ]
