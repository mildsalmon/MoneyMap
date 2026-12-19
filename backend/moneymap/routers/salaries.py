from typing import Literal

from fastapi import APIRouter, Depends, Query, Request

from moneymap.adapters.sqlite.salaries import salary_report, save_salary
from moneymap.dependencies import request_connection
from moneymap.domain.salary import SalaryCommand

router = APIRouter(prefix="/api/salaries", dependencies=[Depends(request_connection)])


@router.get("")
def salaries(request: Request, axis: Literal["pay_month", "deposit_month"] = "pay_month",
             transaction_id: int | None = Query(None, gt=0, lt=2**53)):
    return salary_report(request.state.conn, axis, transaction_id)


@router.post("")
def save(body: SalaryCommand, request: Request):
    return save_salary(request.state.conn, body)
