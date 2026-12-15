import hashlib
from collections import Counter

from moneymap.domain.errors import DomainConflictError
from moneymap.domain.loan import (
    Allocation,
    Contract,
    LoanCommand,
    Rate,
    Statement,
    check_principal,
    summarize,
)

from .allocations import REPORTABLE
from .common import _account_write

USER_KRW = "a.currency='KRW' AND a.is_system=0"
GROUPED = "(a.is_placeholder=1 OR EXISTS(SELECT 1 FROM accounts child WHERE child.parent_id=a.id))"
CONTRACTS = f"""SELECT loan.*, {GROUPED} AS account_grouped
 FROM loans loan JOIN accounts a ON a.id=loan.account_id"""
ELIGIBLE = f"{REPORTABLE} AND {USER_KRW} AND typeof(p.amount)='integer'"
POSTINGS = f"""
 SELECT p.id posting_id,t.id transaction_id,t.edit_version transaction_version,
        t.date,t.description,a.id account_id,a.name account,a.type,p.amount
 FROM postings p JOIN accounts a ON a.id=p.account_id JOIN transactions t ON t.id=p.txn_id
 WHERE {ELIGIBLE} AND NOT {GROUPED}
 AND (a.type='liability' OR (a.type='expense' AND p.amount>0))
"""


def candidates(conn, day):
    return [
        dict(dict(row), amount=str(row["amount"]))
        for row in conn.execute(
            POSTINGS + " AND t.date<=? ORDER BY t.date DESC,p.id DESC", (day,)
        )
    ]


def entries(conn, loan_id):
    rows = conn.execute(
        f"""
        SELECT entry.*,t.description,t.id IS NULL AS needs_relink
        FROM loan_allocations entry
        JOIN loans loan ON loan.id=entry.loan_id
        LEFT JOIN postings p ON p.id=entry.live_posting_id AND p.amount=entry.posting_amount
        LEFT JOIN accounts a ON a.id=p.account_id
        LEFT JOIN transactions t ON t.id=p.txn_id AND t.id=entry.transaction_id
        AND t.edit_version=entry.transaction_version AND {ELIGIBLE}
        AND ((entry.kind='interest' AND a.type='expense' AND p.amount>0 AND NOT {GROUPED})
             OR (entry.kind<>'interest' AND a.id=loan.account_id AND a.type='liability'))
        WHERE entry.loan_id=? ORDER BY entry.posting_date,entry.id
    """,
        (loan_id,),
    )
    return [
        dict(
            dict(row),
            allocated_amount=str(row["allocated_amount"]),
            posting_amount=str(row["posting_amount"]),
            needs_relink=bool(row["needs_relink"]),
        )
        for row in rows
    ]


def loan_report(conn, as_of_date: str):
    """Use the caller's read snapshot, including when reused by simulations."""
    loans = []
    totals = Counter()
    for loan in conn.execute(CONTRACTS + " ORDER BY loan.id"):
        key = (loan["id"],)
        rates = [
            dict(row)
            for row in conn.execute(
                "SELECT effective_date,annual_rate FROM loan_rate_history WHERE loan_id=? ORDER BY effective_date",
                key,
            )
        ]
        statements = [
            dict(row)
            for row in conn.execute(
                """SELECT statement_date,CAST(statement_balance AS TEXT) statement_balance,
            CAST(principal AS TEXT) principal,CAST(interest AS TEXT) interest,memo FROM loan_statements WHERE loan_id=?""",
                key,
            )
        ]
        allocations = entries(conn, loan["id"])
        opening, limit = loan["opening_principal"], loan["credit_limit"]
        result = summarize(opening, limit, rates, allocations, statements, as_of_date)
        totals[loan["account_id"]] += int(result["closing_principal"])
        loans.append(
            dict(
                dict(loan),
                account_grouped=bool(loan["account_grouped"]),
                opening_principal=str(opening),
                credit_limit=str(limit) if limit else None,
                rates=rates,
                allocations=allocations,
                **result,
            )
        )
    accounts = []
    for row in conn.execute(
        f"""SELECT a.id,a.name,a.archived,{GROUPED} AS grouped,coalesce((
        SELECT balance FROM account_balance_history WHERE account_id=a.id AND currency='KRW' AND date<=?
        ORDER BY date DESC,txn_id DESC LIMIT 1),0) AS balance
        FROM accounts a WHERE a.type='liability' AND {USER_KRW}
        AND (NOT {GROUPED} OR a.id IN (SELECT account_id FROM loans)) ORDER BY a.id""",
        (as_of_date,),
    ):
        balance = -int(row["balance"])
        total = totals[row["id"]]
        accounts.append(
            dict(
                id=row["id"],
                name=row["name"],
                archived=bool(row["archived"]),
                grouped=bool(row["grouped"]),
                ledger_balance=str(balance),
                contract_total=str(total),
                unallocated=str(balance - total),
            )
        )
    return dict(loans=loans, accounts=accounts, as_of_date=as_of_date)


def _allocate(conn, loan_id, change):
    loan = conn.execute(CONTRACTS + " WHERE loan.id=?", (loan_id,)).fetchone()
    if loan["account_grouped"]:
        raise DomainConflictError(
            "계약을 말단 부채 계정으로 이전한 뒤 분개를 연결하세요"
        )
    source = conn.execute(
        POSTINGS + " AND p.id=? AND t.id=? AND t.edit_version=?",
        (change.posting_id, change.transaction_id, change.transaction_version),
    ).fetchone()
    if not source:
        raise DomainConflictError(
            "거래가 바뀌었거나 연결할 수 없습니다. 분개를 다시 선택하세요"
        )
    if change.kind == "interest":
        if source["type"] != "expense":
            raise DomainConflictError("이자는 원화 비용 분개를 선택하세요")
    elif source["account_id"] != loan["account_id"] or (source["amount"] < 0) != (
        change.kind == "drawdown"
    ):
        raise DomainConflictError("계약 계정과 인출·상환 방향을 확인하세요")
    if (
        change.statement_date
        and not conn.execute(
            "SELECT 1 FROM loan_statements WHERE loan_id=? AND statement_date=?",
            (loan_id, change.statement_date),
        ).fetchone()
    ):
        raise DomainConflictError("계약에 등록된 명세를 선택하세요")
    used = sum(
        row[0]
        for row in conn.execute(
            """SELECT allocated_amount FROM loan_allocations
        WHERE live_posting_id=? AND transaction_id=? AND transaction_version=? AND posting_amount=? AND id IS NOT ?""",
            (
                change.posting_id,
                change.transaction_id,
                change.transaction_version,
                source["amount"],
                change.allocation_id,
            ),
        )
    )
    if used + change.allocated_amount > abs(source["amount"]):
        raise DomainConflictError("전체 계약의 배분 합계가 분개 금액보다 큽니다")
    values = (
        change.kind,
        change.transaction_id,
        change.posting_id,
        change.transaction_version,
        source["amount"],
        source["date"],
        change.allocated_amount,
        change.statement_date,
    )
    verify_principal = change.kind in ("regular_principal", "extra_principal")
    if change.allocation_id is not None:
        drawdowns = {
            row["id"]: row
            for row in entries(conn, loan_id)
            if row["kind"] == "drawdown"
        }
        previous = drawdowns.pop(change.allocation_id, None)
        if previous and not verify_principal:
            pending = any(row["needs_relink"] for row in drawdowns.values())
            increase_only = (
                change.kind == "drawdown"
                and change.posting_id == previous["live_posting_id"]
                and source["date"] == previous["posting_date"]
                and change.statement_date == previous["statement_date"]
                and change.allocated_amount > int(previous["allocated_amount"])
            )
            verify_principal = not (
                pending and (previous["needs_relink"] or increase_only)
            )
        if not conn.execute(
            """UPDATE loan_allocations SET kind=?,transaction_id=?,live_posting_id=?,
            transaction_version=?,posting_amount=?,posting_date=?,allocated_amount=?,statement_date=?
            WHERE loan_id=? AND id=?""",
            (*values, loan_id, change.allocation_id),
        ).rowcount:
            raise DomainConflictError("이 계약의 배분을 선택하세요")
    else:
        conn.execute(
            """INSERT INTO loan_allocations(loan_id,original_posting_id,kind,transaction_id,live_posting_id,
            transaction_version,posting_amount,posting_date,allocated_amount,statement_date) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (loan_id, change.posting_id, *values),
        )
    if verify_principal:
        check_principal(loan["opening_principal"], entries(conn, loan_id))


def _apply(conn, loan_id, change):
    if isinstance(change, Contract):
        if not conn.execute(
            f"""SELECT 1 FROM accounts a WHERE a.id=? AND a.type='liability' AND {USER_KRW} AND NOT {GROUPED}
            AND (a.archived=0 OR EXISTS(SELECT 1 FROM loans WHERE id=? AND account_id=a.id))""",
            (change.account_id, loan_id),
        ).fetchone():
            raise DomainConflictError("활성 원화 부채 말단 계정을 선택하세요")
        values = (
            change.account_id,
            change.name,
            change.opening_principal,
            change.credit_limit,
        )
        if loan_id is None:
            return conn.execute(
                "INSERT INTO loans(account_id,name,opening_principal,credit_limit,version) VALUES(?,?,?,?,1)",
                values,
            ).lastrowid
        old = conn.execute(CONTRACTS + " WHERE loan.id=?", (loan_id,)).fetchone()
        rows = entries(conn, loan_id)
        if old["account_id"] != change.account_id and rows:
            if not old["account_grouped"]:
                raise DomainConflictError(
                    "분개를 연결한 계약은 부채 계정을 바꿀 수 없습니다"
                )
            conn.execute(
                "UPDATE loan_allocations SET live_posting_id=NULL WHERE loan_id=?",
                (loan_id,),
            )
        elif change.opening_principal < old["opening_principal"]:
            check_principal(change.opening_principal, rows)
        conn.execute(
            "UPDATE loans SET account_id=?,name=?,opening_principal=?,credit_limit=? WHERE id=?",
            (*values, loan_id),
        )
    elif isinstance(change, Rate):
        key = (loan_id, change.effective_date)
        if change.replace:
            if not conn.execute(
                "UPDATE loan_rate_history SET annual_rate=? WHERE loan_id=? AND effective_date=?",
                (change.annual_rate, *key),
            ).rowcount:
                raise DomainConflictError("수정할 금리가 없습니다")
        elif not conn.execute(
            "INSERT INTO loan_rate_history VALUES(?,?,?) ON CONFLICT DO NOTHING",
            (*key, change.annual_rate),
        ).rowcount:
            raise DomainConflictError("같은 적용일에 이미 금리가 있습니다")
    elif isinstance(change, Statement):
        key = (loan_id, change.statement_date)
        values = (
            change.statement_balance,
            change.principal,
            change.interest,
            change.memo,
        )
        if change.replace:
            if not conn.execute(
                """UPDATE loan_statements SET statement_balance=?,principal=?,interest=?,memo=?
                WHERE loan_id=? AND statement_date=?""",
                (*values, *key),
            ).rowcount:
                raise DomainConflictError("수정할 명세가 없습니다")
        elif not conn.execute(
            "INSERT INTO loan_statements VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING",
            (*key, *values),
        ).rowcount:
            raise DomainConflictError("같은 날짜에 이미 명세가 있습니다")
    elif isinstance(change, Allocation):
        _allocate(conn, loan_id, change)
    return loan_id


def save_loan(conn, command: LoanCommand):
    key = str(command.request_id)
    digest = hashlib.sha256(command.model_dump_json().encode()).hexdigest()
    with _account_write(conn):
        receipt = conn.execute(
            "SELECT * FROM loan_requests WHERE request_id=?", (key,)
        ).fetchone()
        if receipt:
            if receipt["payload_hash"] != digest:
                raise DomainConflictError("다른 저장에 사용한 요청 번호입니다")
            return dict(id=receipt["loan_id"], version=receipt["result_version"])
        if command.id is not None:
            if not conn.execute(
                "UPDATE loans SET version=version+1 WHERE id=? AND version=?",
                (command.id, command.version),
            ).rowcount:
                raise DomainConflictError(
                    "계약이 바뀌었습니다. 최신 내용을 확인하세요", code="stale_loan"
                )
        elif command.version or not isinstance(command.change, Contract):
            raise DomainConflictError("신규 계약부터 등록하세요")
        loan_id = _apply(conn, command.id, command.change)
        version = command.version + 1
        conn.execute(
            "INSERT INTO loan_requests VALUES(?,?,?,?)", (key, digest, loan_id, version)
        )
        return dict(id=loan_id, version=version)
