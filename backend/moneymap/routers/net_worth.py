from fastapi import APIRouter, Depends, Request

from moneymap.adapters.sqlite.net_worth import compare
from moneymap.dependencies import request_connection
from moneymap.domain.allocation import Month

router = APIRouter(prefix="/api/net-worth", dependencies=[Depends(request_connection)])


@router.get("")
def report(request: Request, start: Month, end: Month):
    return compare(request.state.conn, start, end)
