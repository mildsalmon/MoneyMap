"""One statement per explicitly linked deposit. Money travels as minor-unit strings."""
from collections import defaultdict
from datetime import date, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .errors import DomainValidationError


def checked(value: int) -> int:
    if not -(2**63) <= value < 2**63:
        raise DomainValidationError("급여 합계가 저장 가능한 정수 범위를 넘습니다")
    return value


def composition(items, actual: int | None) -> dict:
    earnings = checked(sum(i["amount"] for i in items if i["kind"] == "earning"))
    deductions = checked(sum(i["amount"] for i in items if i["kind"] == "deduction"))
    net = earnings - deductions
    return dict(earnings=str(earnings), deductions=str(deductions), net=str(net),
                difference=None if actual is None else str(checked(actual - net)))


def monthly(rows, axis: str) -> list[dict]:
    totals = defaultdict(int)
    for row in rows:
        if row["actual"] is not None:
            month = row[axis]
            totals[month] = checked(totals[month] + int(row["actual"]))
    result = []
    for month, amount in sorted(totals.items(), reverse=True):
        first = date.fromisoformat(month + "-01")
        previous = (first - timedelta(days=1)).isoformat()[:7] if first > date.min else None
        delta = str(amount - totals[previous]) if previous in totals else None
        result.append(dict(month=month, actual=str(amount), delta=delta))
    return result


class SalaryItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["earning", "deduction"]
    amount: int = Field(strict=True, gt=0, lt=2**63)

    @field_validator("amount", mode="before")
    @classmethod
    def minor(cls, value):
        if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
            return int(value)
        return value


class SalaryCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int | None = Field(default=None, strict=True, gt=0, lt=2**53)
    request_id: UUID
    version: int = Field(strict=True, ge=0, lt=2**53)
    transaction_id: int = Field(strict=True, gt=0, lt=2**53)
    posting_id: int = Field(strict=True, gt=0, lt=2**53)
    transaction_version: str = Field(pattern=r"^[0-9a-f]{32}$")
    currency: Literal["KRW"]
    pay_month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    items: list[SalaryItem] = Field(min_length=1, max_length=100)

    @field_validator("pay_month")
    @classmethod
    def valid_month(cls, value):
        date.fromisoformat(value + "-01")
        return value
