from fastapi import APIRouter, Depends, Request

from moneymap.adapters.sqlite.loans import candidates, loan_report, save_loan
from moneymap.dependencies import request_connection
from moneymap.domain.loan import Day, LoanCommand

router = APIRouter(prefix="/api/loans", dependencies=[Depends(request_connection)])


@router.post("")
def save(body: LoanCommand, request: Request):
    return save_loan(request.state.conn, body)


@router.get("")
def report(request: Request, as_of_date: Day, include_postings: bool = True):
    conn = request.state.conn
    return dict(
        **loan_report(conn, as_of_date),
        postings=candidates(conn, as_of_date) if include_postings else [],
    )
