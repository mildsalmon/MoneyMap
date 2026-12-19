from typing import Literal

from fastapi import APIRouter, Depends, Query, Request

from moneymap.adapters.sqlite import expense_review
from moneymap.dependencies import request_connection
from moneymap.domain.expense_review import Command
from moneymap.domain.loan import Day

router = APIRouter(
    prefix="/api/expense-review", dependencies=[Depends(request_connection)]
)


@router.get("")
def report(
    request: Request,
    start: Day,
    end: Day,
    basis: Literal["transaction", "settlement"] = "transaction",
    groups: list[str] = Query(default=[]),
):
    return expense_review.report(request.state.conn, start, end, basis, set(groups))


@router.post("")
def save(request: Request, body: Command):
    return expense_review.save(request.state.conn, body)
