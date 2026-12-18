"""Classification is manual. Refunds only inherit a live, explicitly chosen source."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .allocation import Id
from .errors import DomainConflictError
from .money import PositiveMinor


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reference(Input):
    posting_id: Id
    transaction_version: str = Field(pattern=r"^[0-9a-f]{32}$")


class Classify(Reference):
    action: Literal["classify"]
    state: Literal["unknown", "candidate", "excluded"]
    reason: str = Field(default="", max_length=250)
    refund_for: Reference | None = None


class Share(Input):
    posting_id: Id
    amount: PositiveMinor


class Distribute(Input):
    action: Literal["distribute"]
    settlement_id: Id
    token: str
    mode: Literal["direct", "proportional"] = "direct"
    amounts: list[Share] = []


class Command(Input):
    request_id: UUID
    version: int = Field(strict=True, ge=0, lt=2**53)
    change: Classify | Distribute = Field(discriminator="action")


def summarize(rows):
    sums = dict(candidate=0, excluded=0, unknown=0)
    for row in rows:
        sums[row["state"]] += int(row["amount"])
    return dict(total=str(sum(sums.values())), **{k: str(v) for k, v in sums.items()})


def prorate(amount, weights):
    # Largest remainders first, then stable IDs. No floating-point conversions.
    total = sum(weights.values())
    if not total:
        return {}
    shares = {k: divmod(w * amount, total) for k, w in weights.items()}
    left = amount - sum(q for q, r in shares.values())
    extra = set(sorted(shares, key=lambda k: (-shares[k][1], k))[:left])
    return {k: q + (k in extra) for k, (q, r) in shares.items() if q or k in extra}


def distribution(change, limit, capacity, available):
    # A payment may cover only part of a transaction. Respect both the
    # transaction's assigned payment and the individual expense caps.
    if change.mode == "proportional":
        if change.amounts:
            raise DomainConflictError(
                "비례 배분에 직접 입력한 금액을 함께 보낼 수 없습니다"
            )
        weights = {
            txn: min(capacity[txn], sum(vals.values()))
            for txn, vals in available.items()
        }
        slices = prorate(min(limit, sum(weights.values())), weights)
        result = {
            pid: n
            for txn, value in slices.items()
            for pid, n in prorate(value, available[txn]).items()
        }
        if not result:
            raise DomainConflictError("배분할 수 있는 비용 분개가 없습니다")
        return result
    result = {s.posting_id: s.amount for s in change.amounts}
    if len(result) != len(change.amounts) or sum(result.values()) > limit:
        raise DomainConflictError("분개 중복 또는 결제액 초과입니다")
    seen = set()
    for txn, vals in available.items():
        if sum(result.get(k, 0) for k in vals) > capacity[txn] or any(
            result.get(k, 0) > n for k, n in vals.items()
        ):
            raise DomainConflictError("납부액 또는 비용 분개 금액을 초과했습니다")
        seen.update(vals)
    if result.keys() - seen:
        raise DomainConflictError("일정과 연결한 비용 분개를 선택하세요")
    return result
