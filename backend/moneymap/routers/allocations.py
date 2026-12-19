from typing import Literal

from fastapi import APIRouter, Depends, Query, Request

from moneymap.adapters.sqlite.allocations import allocation_report, save_target
from moneymap.dependencies import request_connection
from moneymap.domain.allocation import Month, Target

router = APIRouter(
    prefix="/api/allocations", dependencies=[Depends(request_connection)]
)


@router.post("")
def save(body: Target, request: Request):
    return save_target(request.state.conn, body)


@router.get("")
def report(
    request: Request,
    month: Month,
    income_basis: Literal["salary_only", "total_income"] = "salary_only",
    rounding: Literal["half_up", "floor"] = "half_up",
    months: int = Query(3, ge=1, le=12),
):
    return allocation_report(request.state.conn, month, income_basis, rounding, months)
