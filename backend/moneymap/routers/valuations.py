from fastapi import APIRouter, Depends, Query, Request

from moneymap.adapters.sqlite.valuations import save_valuation, valuation_report
from moneymap.dependencies import request_connection
from moneymap.domain.allocation import Month
from moneymap.domain.valuation import Valuation

router = APIRouter(prefix="/api/valuations", dependencies=[Depends(request_connection)])


@router.post("")
def save(request: Request, command: Valuation):
    return save_valuation(request.state.conn, command)


@router.get("")
def report(request: Request, month: Month, account_id: int = Query(gt=0, lt=2**53)):
    return valuation_report(request.state.conn, account_id, month)
