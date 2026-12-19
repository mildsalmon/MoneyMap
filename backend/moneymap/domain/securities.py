from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from .fx import Currency
from .money import PositiveMinor, parse_minor
from pydantic import BeforeValidator

Key = Annotated[int, Field(strict=True, gt=0, lt=2**53)]
Minor = Annotated[int, Field(strict=True, ge=0, lt=2**63), BeforeValidator(parse_minor)]
Symbol = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\x00-\x1f]+$"
    ),
]


class CashLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction_id: Key
    posting_id: Key
    transaction_version: str = Field(pattern=r"^[0-9a-f]{32}$")


class SecurityEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Key | None = None
    request_id: UUID
    version: int = Field(strict=True, ge=0, lt=2**53)
    account_id: Key
    symbol: Symbol
    currency: Currency | Literal["KRW"]
    link: CashLink | None = None
    fee: Minor


class Dividend(SecurityEntry):
    day: date
    gross: PositiveMinor
    tax: Minor

    @model_validator(mode="after")
    def amounts(self):
        if self.tax + self.fee > self.gross:
            raise ValueError("세금과 비용은 세전액을 넘을 수 없습니다")
        return self
