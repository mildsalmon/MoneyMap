from __future__ import annotations

import calendar
import datetime


from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from moneymap.amounts_json import preserve_posting_precision

from moneymap.adapters.sqlite.entry_hints import entry_hints
from moneymap.adapters.sqlite.transaction_input import SqliteTransactionInputQueries
from moneymap.adapters.sqlite.expense_days import expense_accounts
from moneymap.adapters.sqlite.transaction_history import SqliteTransactionHistory
from moneymap.app_services.transaction_input import last_pair, recent_inputs
from moneymap.domain.entry_hints import EntryHints
from moneymap.domain.transaction_input import LastPair, RecentInput
from moneymap.domain.transaction_edit import TransactionEdit
from moneymap.domain.errors import DomainNotFoundError

from moneymap.dependencies import repos, request_connection
from moneymap.domain import (
    ACTUAL_SCENARIO_ID,
    Money,
    Posting,
    Transaction,
)

router = APIRouter(dependencies=[Depends(request_connection)])

MAX_DESCRIPTION_LENGTH = 2_000
MAX_MEMO_LENGTH = 10_000
MAX_TAGS = 20
MAX_TAG_LENGTH = 50
MAX_POSTINGS = 100
MAX_TRANSACTION_TOTAL = 9_007_199_254_740_991


class PostingIn(BaseModel):
    category_id: int | None = Field(default=None, strict=True, gt=0, le=2**53 - 1)
    account_id: int = Field(strict=True, gt=0)
    amount: int = Field(
        strict=True,
        ge=-MAX_TRANSACTION_TOTAL,
        le=MAX_TRANSACTION_TOTAL,
    )  # KRW 정수, +차변/−대변


class TransactionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: datetime.date
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)
    memo: str = Field(default="", max_length=MAX_MEMO_LENGTH)
    tags: list[str] = Field(default_factory=list, max_length=MAX_TAGS)
    postings: list[PostingIn] = Field(min_length=2, max_length=MAX_POSTINGS)

    @model_validator(mode="after")
    def _bounded_totals(self) -> "TransactionIn":
        if any(
            not tag.strip() or len(tag.strip()) > MAX_TAG_LENGTH for tag in self.tags
        ):
            raise ValueError("태그는 공백이 아닌 50자 이하 문자열이어야 합니다")
        debit = sum(posting.amount for posting in self.postings if posting.amount > 0)
        credit = -sum(posting.amount for posting in self.postings if posting.amount < 0)
        if debit > MAX_TRANSACTION_TOTAL or credit > MAX_TRANSACTION_TOTAL:
            raise ValueError("거래 합계가 허용 범위를 넘습니다")
        return self


@router.get("/api/opening-balances")
def list_opening_balances(request: Request):
    return repos(request)["txns"].find_opening_balances()


@router.get("/api/transactions")
def list_transactions(
    request: Request,
    scenario_id: int = Query(default=1, ge=1, le=1),
    exact_minor: bool = False,
    month: str | None = Query(default=None, pattern=r"^[0-9]{4}-[0-9]{2}$"),
):
    start = end = None
    if month is not None:
        try:
            start = datetime.date.fromisoformat(month + "-01")
        except ValueError as exc:
            raise HTTPException(422, detail="올바른 연월을 입력하세요") from exc
        end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    items = [
        t.model_dump()
        for t in repos(request)["txns"].find_by_scenario(scenario_id, start, end)
    ]
    if exact_minor:
        exchanges = {
            txn_id: trade_id
            for trade_id, *links in request.state.conn.execute(
                "SELECT id, krw_txn, native_txn, legacy_txn FROM fx_trades"
            )
            for txn_id in links
            if txn_id is not None
        }
        for item in items:
            preserve_posting_precision(item)
            if item["id"] in exchanges:
                item["fx_id"] = exchanges[item["id"]]
    return items


@router.get("/api/tags")
def list_tags(request: Request):
    return [
        row["name"]
        for row in request.state.conn.execute("SELECT name FROM tags ORDER BY name_key")
    ]


@router.get("/api/transaction-history")
def transaction_history(
    request: Request,
    start: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    tag: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    account_id: int | None = Query(default=None, gt=0, le=9_007_199_254_740_991),
    account_ids: str | None = None,
    include_descendants: bool = Query(default=True),
):
    for key in ("account_id", "account_ids", "include_descendants"):
        if len(request.query_params.getlist(key)) > 1:
            raise HTTPException(422, detail="계정 조회 조건은 하나씩 지정하세요")
    if account_ids is not None and account_id is not None:
        raise HTTPException(
            422, detail="단일 계정과 비용 계정 집합은 함께 지정할 수 없습니다"
        )
    if (
        account_id is None
        and account_ids is None
        and "include_descendants" in request.query_params
    ):
        raise HTTPException(422, detail="하위 계정 조회에는 계정과목을 지정하세요")
    if (
        account_id is not None
        and not request.state.conn.execute(
            "SELECT 1 FROM accounts WHERE id=?", (account_id,)
        ).fetchone()
    ):
        raise HTTPException(404, detail="계정과목을 찾을 수 없습니다")
    try:
        start_date, end_date = (
            datetime.date.fromisoformat(start),
            datetime.date.fromisoformat(end),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="올바른 시작일과 종료일을 입력하세요"
        ) from exc
    if start_date > end_date:
        raise HTTPException(
            status_code=422, detail="종료일은 시작일과 같거나 이후여야 합니다"
        )
    conn = request.state.conn
    selected = expense_accounts(conn, account_ids, descendants=include_descendants)
    return SqliteTransactionHistory(conn).page(
        start_date,
        end_date,
        tag,
        page,
        account_id,
        include_descendants,
        expense_ids=selected,
    )


@router.post("/api/transactions", status_code=201)
def create_transaction(body: TransactionIn, request: Request):
    try:
        txn = Transaction(
            scenario_id=ACTUAL_SCENARIO_ID,
            date=body.date,
            description=body.description,
            memo=body.memo,
            tags=body.tags,
            postings=[
                Posting(
                    account_id=p.account_id,
                    amount=Money(amount=p.amount),
                    category_id=p.category_id,
                )
                for p in body.postings
            ],
        )
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    saved = repos(request)["txns"].save(txn)
    return saved.model_dump()


@router.delete("/api/transactions/{txn_id}")
def delete_transaction(txn_id: int, request: Request):
    ok = repos(request)["txns"].delete(txn_id, scenario_id=ACTUAL_SCENARIO_ID)
    if not ok:
        raise HTTPException(
            status_code=404,
            detail={"code": "transaction_not_found", "message": "거래가 없습니다"},
        )
    return {"deleted": txn_id}


@router.get("/api/transactions/{txn_id}")
def get_transaction(txn_id: int, request: Request):
    detail = repos(request)["txns"].find_edit_detail(txn_id)
    if detail is None:
        raise DomainNotFoundError("거래가 없습니다", code="transaction_not_found")
    return detail.model_dump(mode="json")


@router.put("/api/transactions/{txn_id}")
def edit_transaction(txn_id: int, body: TransactionEdit, request: Request):
    return repos(request)["txns"].update(txn_id, body)


@router.post("/api/transactions/{txn_id}/edit-result")
def resolve_transaction_edit(txn_id: int, body: TransactionEdit, request: Request):
    return repos(request)["txns"].resolve_edit(txn_id, body)


@router.get("/api/transaction-input/entry-hints")
def input_entry_hints(
    request: Request,
    date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    memo: str = Query(..., max_length=MAX_DESCRIPTION_LENGTH),
) -> EntryHints:
    try:
        day = datetime.date.fromisoformat(date)
    except ValueError as exc:
        raise HTTPException(422, detail="올바른 거래일을 입력하세요") from exc
    return entry_hints(request.state.conn, memo, day)


@router.get("/api/transaction-input/last-pair", response_model=LastPair)
def input_last_pair(
    request: Request, item: str = Query(...), on: datetime.date | None = None
):
    return last_pair(SqliteTransactionInputQueries(request.state.conn, on), item)


@router.get("/api/transaction-input/recent", response_model=list[RecentInput])
def input_recent(
    request: Request,
    limit: int = Query(5, ge=1, le=20),
    before_id: int | None = Query(None, ge=1, le=2**63 - 1),
):
    return recent_inputs(
        SqliteTransactionInputQueries(request.state.conn), limit, before_id
    )
