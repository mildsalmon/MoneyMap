"""Contract balances use actual posting dates, not statement assignments."""

from collections import Counter
from datetime import date
from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from .allocation import Amount, Id
from .errors import DomainConflictError
from .money import PositiveMinor

Day = Annotated[
    str,
    Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"),
    AfterValidator(lambda value: date.fromisoformat(value).isoformat()),
]

Kind = Literal["drawdown", "regular_principal", "extra_principal", "interest"]


class LoanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Contract(LoanInput):
    action: Literal["contract"]
    account_id: Id
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    opening_principal: Amount
    credit_limit: PositiveMinor | None = None
    currency: Literal["KRW"] = "KRW"


class Rate(LoanInput):
    action: Literal["rate"]
    replace: bool = Field(default=False, strict=True)
    effective_date: Day
    annual_rate: str = Field(pattern=r"^[0-9]+(\.[0-9]+)?$")


class Statement(LoanInput):
    action: Literal["statement"]
    replace: bool = Field(default=False, strict=True)
    statement_date: Day
    statement_balance: Amount
    principal: Amount | None = None
    interest: Amount | None = None
    memo: str = ""


class Allocation(LoanInput):
    action: Literal["allocate"]
    allocation_id: Id | None = None
    transaction_id: Id
    transaction_version: str
    posting_id: Id
    kind: Kind
    allocated_amount: PositiveMinor
    statement_date: Day | None = None


class LoanCommand(LoanInput):
    request_id: UUID
    id: Id | None = None
    version: int = Field(strict=True, ge=0, lt=2**53)
    change: Contract | Rate | Statement | Allocation = Field(discriminator="action")


def check_principal(opening, entries):
    movements = Counter()
    for row in entries:
        if row["needs_relink"] or row["kind"] == "interest":
            continue
        sign = 1 if row["kind"] == "drawdown" else -1
        movements[row["posting_date"], row["transaction_id"]] += sign * int(
            row["allocated_amount"]
        )
    balance = opening
    for key in sorted(movements):
        balance += movements[key]
        if balance < 0:
            raise DomainConflictError(f"{key[0]} 상환액이 잔여 원금보다 큽니다")


def summarize(opening, limit, rates, entries, statements, as_of_date):
    totals = Counter()
    valid = iter(
        sorted(
            (row for row in entries if not row["needs_relink"]),
            key=lambda row: row["posting_date"],
        )
    )
    entry = next(valid, None)
    comparisons = []
    dates = {
        row["statement_date"]: row
        for row in statements
        if row["statement_date"] <= as_of_date
    }
    for day in sorted(dates.keys() | {as_of_date}):
        while entry and entry["posting_date"] <= day:
            totals[entry["kind"]] += int(entry["allocated_amount"])
            entry = next(valid, None)
        closing = (
            opening
            + totals["drawdown"]
            - totals["regular_principal"]
            - totals["extra_principal"]
        )
        if day in dates:
            comparisons.append(
                dict(
                    **dates[day],
                    closing_principal=str(closing),
                    difference=str(closing - int(dates[day]["statement_balance"])),
                )
            )
    rate = max(
        (row for row in rates if row["effective_date"] <= as_of_date),
        key=lambda row: row["effective_date"],
        default=None,
    )
    return dict(
        **{kind: str(totals[kind]) for kind in get_args(Kind)},
        closing_principal=str(closing),
        remaining_limit=str(limit - closing) if limit is not None else None,
        annual_rate=rate["annual_rate"] if rate else None,
        statements=comparisons,
    )
