"""Due-month obligations and settlement-month cash use independent clocks."""

from collections import defaultdict
from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

Rollover = Literal["none", "next_business_day"]


def displayed(day: str | None, rollover: Rollover):
    if day is None or rollover == "none":
        return day
    value = date.fromisoformat(day)
    if value.weekday() >= 5:
        value += timedelta(days=7 - value.weekday())
    return value.isoformat()


def stage_totals(allocations):
    totals = {"payment": 0, "settlement": 0}
    for link in allocations:
        if not link["needs_relink"]:
            totals[link["stage"]] += int(link["allocated_amount"])
    return totals


def monthly(records, month: str, as_of: str, rollover: Rollover = "none"):
    """as_of determines delinquency. Stage totals include every live allocation."""
    rows = []
    cash = defaultdict(int)
    overdue = unpaid = unscheduled = 0
    for record in records:
        totals = stage_totals(record["allocations"])
        paid, settled = totals["payment"], totals["settlement"]
        remaining = int(record["amount"]) - paid
        outstanding = int(record["amount"]) - settled
        due = displayed(record["due_date"], rollover)
        day = displayed(record["settlement_date"], rollover)
        if outstanding and day and day[:7] == month:
            cash[day] += outstanding
        if due[:7] != month:
            continue
        late = as_of > due and remaining > 0
        unpaid += remaining
        if late:
            overdue += remaining
        if not day:
            unscheduled += outstanding
        rows.append(
            dict(
                record,
                display_due=due,
                display_settlement=day,
                paid_total=str(paid),
                settled_total=str(settled),
                unpaid_remaining=str(remaining),
                unsettled_remaining=str(outstanding),
                overdue=late,
            )
        )
    return dict(
        rows=rows,
        unpaid_total=str(unpaid),
        overdue_total=str(overdue),
        unscheduled_settlement_total=str(unscheduled),
        cash={day: str(value) for day, value in sorted(cash.items())},
    )


def minor(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        return int(value)
    return value


def iso(value):
    return date.fromisoformat(value).isoformat()


Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"), AfterValidator(iso)]
Id = Annotated[int, Field(strict=True, gt=0, lt=2**53)]
Amount = Annotated[int, Field(strict=True, gt=0, lt=2**63), BeforeValidator(minor)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    version: int = Field(strict=True, ge=0, lt=2**53)


class Schedule(Command):
    id: Id | None = None
    title: str = Field(min_length=1, max_length=160)
    amount: Amount
    due_date: Day
    settlement_date: Day | None = None
    currency: Literal["KRW"] = "KRW"
    account_id: Id | None = None
    category_id: Id | None = None


class Allocation(Command):
    id: Id
    stage: Literal["payment", "settlement"]
    transaction_id: Id
    transaction_version: str = Field(pattern=r"^[0-9a-f]{32}$")
    posting_id: Id
    allocated_amount: Amount
    replace_id: Id | None = None


class SourceSelection(Command):
    month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    source_key: str
    token: str
    id: None = None
