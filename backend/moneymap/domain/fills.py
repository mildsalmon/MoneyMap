"""Apply fills in execution order. Fees are minor units, prices are per whole unit."""

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Annotated, Literal

from pydantic import Field, field_validator

from .errors import DomainValidationError
from .money import MINOR_UNITS
from .securities import Key, SecurityEntry

DecimalText = Annotated[str, Field(pattern=r"^[0-9]{1,18}(\.[0-9]{1,18})?$")]


class Fill(SecurityEntry):
    executed_at: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$")
    sequence: Key
    quantity: DecimalText
    price: DecimalText
    side: Literal["buy", "sell"]

    @field_validator("executed_at")
    @classmethod
    def canonical_kst(cls, v):
        return datetime.fromisoformat(v).isoformat()

    @field_validator("quantity", "price")
    @classmethod
    def positive(cls, v):
        if Fraction(v) <= 0:
            raise ValueError("수량과 단가는 양수여야 합니다")
        return v


def display(number: Fraction, digits=18):
    """Round only for display. Never feed formatted cost back into the fold."""
    scale = 10**digits
    units, rem = divmod(abs(number.numerator) * scale, number.denominator)
    units += int(2 * rem >= number.denominator)
    whole, fraction = divmod(units, scale)
    sign = "-" if number < 0 and units else ""
    return f"{sign}{whole}.{fraction:0{digits}d}".rstrip("0").rstrip(".")


@dataclass
class Holding:
    quantity: Fraction = Fraction()
    cost: Fraction = Fraction()
    realized: Fraction = Fraction()

    def apply(self, row):
        q = Fraction(row["quantity"])
        value = q * Fraction(row["price"])
        fee = Fraction(int(row["fee"]), 10 ** MINOR_UNITS[row["currency"]])
        if row["side"] == "buy":
            self.quantity += q
            self.cost += value + fee
            return Fraction()
        if q > self.quantity:
            raise DomainValidationError(
                f"{row['symbol']} · {row['executed_at']} 매도량이 보유 수량을 넘습니다"
            )
        disposed = self.cost * q / self.quantity
        profit = value - fee - disposed
        self.quantity -= q
        self.cost -= disposed
        self.realized += profit
        return profit
