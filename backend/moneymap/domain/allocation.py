"""Monthly goals. Ratios are decimal percentages (30 means 30%)."""

from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext
from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from .money import parse_minor

Purpose = Literal["spending", "savings", "investment", "debt_principal"]
PURPOSES = get_args(Purpose)
Month = Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$", gt="0000-12")]
Id = Annotated[int, Field(strict=True, gt=0, lt=2**53)]
Amount = Annotated[
    int, Field(strict=True, ge=0, lt=2**63), BeforeValidator(parse_minor)
]
Ratio = Annotated[str, Field(pattern=r"^[0-9]{1,3}(\.[0-9]{1,18})?$")]


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    month: Month
    purpose: Purpose
    version: int = Field(strict=True, ge=0, lt=2**53)
    target_amount: Amount | None = None
    target_ratio: Ratio | None = None
    account_ids: list[Id] = []
    commitment_ids: list[Id] = []

    @model_validator(mode="after")
    def validate_goal(self):
        if (self.target_amount is None) == (self.target_ratio is None):
            raise ValueError("목표 금액과 비율 중 하나를 입력하세요")
        if self.target_ratio and Decimal(self.target_ratio) > 100:
            raise ValueError("목표 비율은 100% 이하여야 합니다")
        for ids in (self.account_ids, self.commitment_ids):
            if len(set(ids)) != len(ids):
                raise ValueError("같은 항목은 한 번만 선택하세요")
        return self


def measures(target, actual, pending, income, rounding):
    with localcontext() as ctx:
        ctx.prec = 64
        goal = target["target_amount"]
        if income and target["target_ratio"] is not None:
            rule = ROUND_HALF_UP if rounding == "half_up" else ROUND_FLOOR
            exact = Decimal(target["target_ratio"]) * income / 100
            goal = str(int(exact.to_integral_value(rounding=rule)))
        ratio = round(Decimal(actual) * 100 / income, 2) if income else None
        return dict(
            goal=goal,
            actual=str(actual),
            pending_planned=str(pending),
            remaining=str(int(goal) - actual - pending) if goal is not None else None,
            actual_ratio=format(ratio.normalize(), "f") if ratio is not None else None,
        )


def recent_months(month, count):
    year, number = map(int, month.split("-"))
    index = year * 12 + number - 1
    return [
        f"{i // 12:04}-{i % 12 + 1:02}"
        for i in range(max(12, index - count + 1), index + 1)
    ]


def average(values):
    if not values:
        return None
    with localcontext() as ctx:
        ctx.prec = 64
        return format(round(Decimal(sum(values)) / len(values), 2).normalize(), "f")
