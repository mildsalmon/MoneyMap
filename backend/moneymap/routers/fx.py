from datetime import date

from fastapi import APIRouter, Depends, Request, Query

from moneymap.adapters.sqlite import fx, fx_legacy, securities
from moneymap.domain.securities import Dividend
from moneymap.domain.fills import Fill
from moneymap.domain.positions_month import MonthPreview
from moneymap.dependencies import request_connection
from moneymap.domain.fx import ApplySelection, LegacySelection, Quote, SaveTrade

router = APIRouter(prefix="/api/fx", dependencies=[Depends(request_connection)])


@router.get("")
def report(day: date, request: Request):
    return fx.report(request.state.conn, day)


@router.post("/trades", status_code=201)
def create(body: SaveTrade, request: Request):
    return fx.save(request.state.conn, body)


@router.put("/trades/{trade_id}")
def edit(trade_id: int, body: SaveTrade, request: Request):
    return fx.save(request.state.conn, body, trade_id)


@router.put("/quotes")
def quote(body: Quote, request: Request):
    return fx.set_quote(request.state.conn, body)


@router.get("/legacy")
def candidates(request: Request):
    return fx_legacy.candidates(request.state.conn)


@router.post("/legacy/preview")
def preview(body: LegacySelection, request: Request):
    conn = request.state.conn
    conn.execute("BEGIN")
    return fx_legacy.preview(conn, body)


@router.post("/legacy/apply")
def apply(body: ApplySelection, request: Request):
    return fx_legacy.apply(request.state.conn, body)


@router.get("/cash-postings")
def cash_postings(request: Request, day: date, account_id: int = Query(gt=0, lt=2**53)):
    return securities.cash_options(request.state.conn, account_id, day)


@router.get("/dividends")
def dividends(request: Request):
    return securities.dividends(request.state.conn)


@router.post("/dividends")
def save_dividend(request: Request, body: Dividend):
    return securities.save_dividend(request.state.conn, body)


@router.get("/fills")
def fills(request: Request):
    return securities.fills(request.state.conn)


@router.post("/fills")
def save_fill(request: Request, body: Fill):
    return securities.save_fill(request.state.conn, body)


@router.get("/investment-accounts")
def investment_accounts(request: Request):
    return securities.accounts(request.state.conn)


@router.post("/positions-month")
def positions_month(request: Request, body: MonthPreview):
    conn = request.state.conn
    conn.execute("BEGIN")
    return securities.positions_month(conn, body)
