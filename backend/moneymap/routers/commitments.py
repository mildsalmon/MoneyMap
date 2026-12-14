from datetime import date

from fastapi import APIRouter, Depends, Query, Request

from moneymap.adapters.sqlite.commitments import (
    commitment_report,
    daily_postings,
    save_commitment,
)
from moneymap.dependencies import request_connection
from moneymap.domain.commitment import Allocation, Rollover, Schedule, SourceSelection

router = APIRouter(prefix="/api/commitments", dependencies=[Depends(request_connection)])


@router.get("")
def report(
    request: Request,
    month: str = Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"),
    as_of: date | None = None,
    weekend_rollover: Rollover = "none",
    transaction_id: int | None = Query(None, gt=0, lt=2**53),
):
    return commitment_report(
        request.state.conn, month, (as_of or date.today()).isoformat(), weekend_rollover, transaction_id
    )


@router.post("")
def save(body: Schedule | Allocation | SourceSelection, request: Request):
    return save_commitment(request.state.conn, body)


@router.get("/postings")
def postings(request: Request, day: date):
    return daily_postings(request.state.conn, day.isoformat())
