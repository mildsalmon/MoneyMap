"""Read-only comparison of exact closing marks against a single account valuation."""

from calendar import monthrange
from datetime import date
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from .fx import Currency, round_won
from .fills import DecimalText, display
from .securities import Key, Minor, Symbol


class Close(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: Symbol
    currency: Currency | Literal["KRW"]
    day: date
    price: DecimalText
    previous: StrictBool = False


class MonthPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: Key
    month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    quotes: list[Close]
    cash: Minor | None = None

    @property
    def day(self):
        first = date.fromisoformat(self.month + "-01")
        return first.replace(day=monthrange(first.year, first.month)[1])

    @model_validator(mode="after")
    def valid_marks(self):
        day = self.day
        seen = set()
        for mark in self.quotes:
            if mark.day > day or (mark.day < day and not mark.previous):
                raise ValueError("월말 종가 또는 확인한 휴장일 직전 종가를 선택하세요")
            key = mark.symbol, mark.currency
            if key in seen:
                raise ValueError("같은 종목과 통화의 종가가 두 개입니다")
            seen.add(key)
        return self


def won(value):
    return (
        str(round_won(abs(value)) * (-1 if value < 0 else 1))
        if value is not None
        else None
    )


def compare(holdings, preview, quotes, valuation):
    marks = {(mark.symbol, mark.currency): mark for mark in preview.quotes}
    rows = []
    values = []
    for (_, symbol, currency), holding in sorted(holdings.items()):
        if not holding.quantity:
            continue
        mark = marks.get((symbol, currency))
        rate = "1" if currency == "KRW" else quotes.get(currency)
        value = holding.quantity * Fraction(mark.price) if mark else None
        gain = value - holding.cost if value is not None else None
        converted = value * Fraction(rate) if rate and value is not None else None
        values.append(converted)
        rows.append(
            dict(
                symbol=symbol,
                currency=currency,
                quantity=display(holding.quantity),
                cost=display(holding.cost),
                rate=rate,
                price=mark.price if mark else None,
                day=mark.day if mark else None,
                won=won(converted),
                gain=display(gain) if gain is not None else None,
                gain_won=won(gain * Fraction(rate))
                if rate and gain is not None
                else None,
            )
        )
    total = sum(values, Fraction()) if None not in values else None
    for row, value in zip(rows, values):
        row["weight"] = display(100 * value / total, 4) if total else None
    manual = valuation["amount"] if valuation else None
    included = bool(valuation["include_cash"]) if valuation else None
    cash = preview.cash if included else 0
    difference = (
        total + cash - manual
        if total is not None and cash is not None and manual is not None
        else None
    )
    return dict(
        rows=rows,
        day=preview.day,
        total=won(total),
        include_cash=included,
        manual=won(manual),
        difference=won(difference),
    )
