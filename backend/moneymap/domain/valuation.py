"""Each month has one scope; a securities-only mark needs separate cash for comparison."""

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from .allocation import Amount, Id, Month


class Valuation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: Id
    month: Month
    version: int = Field(strict=True, ge=0, lt=2**53 - 1)
    amount: Amount
    include_cash: StrictBool = True
    cash_amount: Amount | None = None
    income_confirmed: StrictBool = True

    @model_validator(mode="after")
    def verify_cash(self):
        if self.include_cash and self.cash_amount is not None:
            raise ValueError("현금 포함 평가액에 예수금을 다시 더할 수 없습니다")
        return self


def full_value(mark):
    if not mark:
        return None
    if mark["include_cash"]:
        return mark["amount"]
    if mark["cash_amount"] is not None:
        return mark["amount"] + mark["cash_amount"]
    return None


def as_string(value):
    return str(value) if value is not None else None


def performance(opening, closing, sources):
    start = full_value(opening)
    end = full_value(closing)
    resolved = all(
        item["kind"] != "unknown" and item["won"] is not None for item in sources
    )
    net = realized = gain = change = None
    if resolved:
        net = sum(int(item["won"]) for item in sources if item["kind"] == "transfer")
        if (
            closing
            and closing["income_confirmed"]
            and not any(item["fill_mismatch"] for item in sources)
        ):
            realized = sum(
                int(item["fill_earnings"] or item["won"])
                for item in sources
                if item["kind"] == "earnings"
            )
        if start is not None and end is not None:
            change = end - start - net
            if realized is not None:
                gain = change - realized
    return dict(
        opening=as_string(start),
        closing=as_string(end),
        net_deposit=as_string(net),
        realized=as_string(realized),
        performance=as_string(change),
        valuation_gain=as_string(gain),
    )
