from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request

from moneymap.adapters.sqlite.cash_month import cash_month_report
from moneymap.adapters.sqlite.payoff import payoff_preview
from moneymap.dependencies import request_connection
from moneymap.domain.commitment import Day
from moneymap.domain.payoff import Preview

router = APIRouter(dependencies=[Depends(request_connection)])


@router.get("/api/scenarios/{sid}/cash-month")
def report(
    request: Request,
    sid: Annotated[int, Path(gt=0, lt=2**53)],
    month: Annotated[str, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")],
    as_of_date: Day,
    account_ids: Annotated[list[int] | None, Query()] = None,
):
    return cash_month_report(
        request.state.conn,
        sid,
        month,
        date.fromisoformat(as_of_date),
        account_ids or [],
    )


@router.get("/api/scenarios/{sid}/payoff-preview")
def preview(
    request: Request,
    sid: Annotated[int, Path(gt=0, lt=2**53)],
    params: Annotated[Preview, Query()],
):
    return payoff_preview(request.state.conn, sid, params)
