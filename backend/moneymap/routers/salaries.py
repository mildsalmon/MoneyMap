from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from moneymap.adapters.sqlite.salaries import available_deposits, salary_report, save_salary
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


@router.get("/deposits")
def deposits(request: Request, month: str = Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")):
    try:
        date.fromisoformat(month + "-01")
    except ValueError as exc:
        raise HTTPException(422, "올바른 입금월을 선택하세요.") from exc
    return available_deposits(request.state.conn, month)
