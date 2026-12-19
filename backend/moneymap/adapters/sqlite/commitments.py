from collections import defaultdict

from moneymap.domain.commitment import (
    Allocation,
    Schedule,
    SourceSelection,
    monthly,
    stage_totals,
)
from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.scenario import ACTUAL_SCENARIO_ID

from .commitment_capacity import check_confirmation, check_withdrawal
from .commitment_sources import (
    OUTFLOW_ACCOUNTS,
    candidates,
    request_digest,
    select_source,
)
from .common import _account_write

NON_FX = "NOT EXISTS (SELECT 1 FROM fx_trades WHERE t.id IN (krw_txn,native_txn,legacy_txn))"
OUTFLOWS = f"""
    SELECT p.id posting_id,t.id transaction_id,t.edit_version transaction_version,
           t.date,t.description,a.name account,a.type,p.amount,t.source_rule_id
    FROM postings p JOIN transactions t ON t.id=p.txn_id JOIN accounts a ON a.id=p.account_id
    WHERE t.posted=1 AND t.scenario_id={ACTUAL_SCENARIO_ID}
      AND p.amount<0 AND typeof(p.amount)='integer' AND p.currency='KRW'
      AND a.type IN ('asset','liability') AND a.currency='KRW' AND a.is_system=0
      AND NOT EXISTS (SELECT 1 FROM postings other JOIN accounts b ON b.id=other.account_id
                      WHERE other.txn_id=t.id AND b.is_system=1)
      AND {NON_FX}
"""


def links(conn, where="", params=()):
    return conn.execute(
        f"""
        SELECT l.*,t.edit_version IS NOT l.transaction_version AS needs_relink
        FROM commitment_allocations l
        LEFT JOIN postings p ON p.id=l.live_posting_id AND p.txn_id=l.transaction_id
        LEFT JOIN transactions t ON t.id=p.txn_id AND t.posted=1 AND {NON_FX}
    """
        + where
        + " ORDER BY l.id",
        params,
    )


def confirmed_schedules(conn, due_month=None):
    """Include every month for cash reporting, or only one due month for allocations."""
    params = (due_month,) if due_month else ()
    where = " WHERE substr(due_date,1,7)=?" if due_month else ""
    scope = " WHERE l.commitment_id IN (SELECT id FROM commitments" + where + ")" if due_month else ""
    allocations = defaultdict(list)
    for link in links(conn, scope, params):
        item = dict(link, allocated_amount=str(link["allocated_amount"]))
        item["needs_relink"] = bool(item["needs_relink"])
        allocations[item["commitment_id"]].append(item)
    return [
        dict(r, amount=str(r["amount"]), allocations=allocations[r["id"]])
        for r in conn.execute("SELECT * FROM commitments" + where + " ORDER BY due_date,id", params)
    ]


def commitment_report(conn, month, as_of, rollover="none", transaction_id=None):
    """Caller owns the read snapshot, including any downstream reports."""
    rows = confirmed_schedules(conn)
    postings = []
    if transaction_id:
        postings = [
            dict(p, amount=str(-p["amount"]))
            for p in conn.execute(OUTFLOWS + " AND p.txn_id=? ORDER BY p.id", (transaction_id,))
        ]
    return dict(monthly(rows, month, as_of, rollover), postings=postings, candidates=candidates(conn, month))


def _allocate(conn, command: Allocation):
    posting = conn.execute(
        OUTFLOWS + " AND p.txn_id=? AND p.id=?", (command.transaction_id, command.posting_id)
    ).fetchone()
    if not posting or posting["transaction_version"] != command.transaction_version:
        raise DomainConflictError("거래가 바뀌었거나 연결할 수 없습니다. 출금 분개를 다시 선택하세요")
    if command.stage == "settlement" and posting["type"] != "asset":
        raise DomainConflictError("현금 결제에는 자산 출금 분개를 선택하세요")
    if command.replace_id:
        updated = conn.execute(
            """UPDATE commitment_allocations
            SET revision=revision+1,transaction_id=?,transaction_version=?,live_posting_id=?,allocated_amount=?,allocated_date=?
            WHERE id=? AND commitment_id=? AND stage=?""",
            (
                command.transaction_id,
                command.transaction_version,
                command.posting_id,
                command.allocated_amount,
                posting["date"],
                command.replace_id,
                command.id,
                command.stage,
            ),
        )
        if not updated.rowcount:
            raise DomainConflictError("교체할 배분을 다시 선택하세요")
    else:
        conn.execute(
            """INSERT INTO commitment_allocations
            (commitment_id,stage,transaction_id,transaction_version,original_posting_id,
             live_posting_id,allocated_amount,allocated_date) VALUES(?,?,?,?,?,?,?,?)""",
            (
                command.id,
                command.stage,
                command.transaction_id,
                command.transaction_version,
                command.posting_id,
                command.posting_id,
                command.allocated_amount,
                posting["date"],
            ),
        )
    # A direct bank payment can also settle that very bill. Different bills
    # still compete for the posting, even when linked at different stages.
    by_bill = defaultdict(list)
    for link in links(conn, " WHERE l.live_posting_id=?", (command.posting_id,)):
        by_bill[link["commitment_id"]].append(link)
    used = sum(max(stage_totals(group).values()) for group in by_bill.values())
    if used > -posting["amount"]:
        raise DomainConflictError("출금 분개 금액을 초과했습니다")
    check_withdrawal(conn, command.transaction_id)
    return command.id


def _schedule(conn, command: Schedule):
    if (
        command.account_id is not None
        and not conn.execute(
            OUTFLOW_ACCOUNTS + " AND a.id=:account_id",
            {"account_id": command.account_id, "retained_id": command.id},
        ).fetchone()
    ):
        raise DomainValidationError("사용 중인 원화 자산·부채 말단 계정을 선택하세요")
    values = (
        command.title,
        command.amount,
        command.due_date,
        command.settlement_date,
        command.account_id,
        command.category_id,
    )
    if command.id is not None:
        conn.execute(
            """UPDATE commitments SET title=?,amount=?,due_date=?,settlement_date=?,
                        account_id=?,category_id=? WHERE id=?""",
            (*values, command.id),
        )
        return command.id
    return conn.execute(
        """INSERT INTO commitments
        (title,amount,due_date,settlement_date,account_id,category_id,source_kind,source_id,
         occurrence_date,currency,resolution,version)
        VALUES(?,?,?,?,?,?,'manual',?,?,'KRW','single',1)""",
        (*values, str(command.request_id), command.due_date),
    ).lastrowid


def save_commitment(conn, command):
    key = str(command.request_id)
    digest = request_digest(command)
    with _account_write(conn):
        receipt = conn.execute("SELECT * FROM commitment_requests WHERE request_id=?", (key,)).fetchone()
        if receipt:
            if receipt["payload_hash"] != digest:
                raise DomainConflictError("이미 다른 저장에 사용한 요청 번호입니다")
            return dict(id=receipt["commitment_id"], version=receipt["result_version"])
        if command.id is None:
            if command.version:
                raise DomainConflictError("새 일정은 버전 0으로 저장하세요")
        elif not conn.execute(
            """UPDATE commitments SET version=version+1
                                 WHERE id=? AND version=?""",
            (command.id, command.version),
        ).rowcount:
            current = conn.execute("SELECT due_date FROM commitments WHERE id=?", (command.id,)).fetchone()
            raise DomainConflictError(
                "일정이 변경되었습니다. 최신 내용을 확인하세요", context=dict(current) if current else {}
            )
        if isinstance(command, SourceSelection):
            target = select_source(conn, command)
        elif isinstance(command, Schedule):
            target = _schedule(conn, command)
        else:
            target = _allocate(conn, command)
        if isinstance(command, SourceSelection) or (isinstance(command, Schedule) and command.id):
            check_confirmation(conn, target)
        amount = conn.execute("SELECT amount FROM commitments WHERE id=?", (target,)).fetchone()[0]
        totals = stage_totals(links(conn, " WHERE l.commitment_id=?", (target,)))
        if any(value > amount for value in totals.values()):
            raise DomainConflictError("일정 금액을 초과했습니다")
        version = command.version + 1
        conn.execute("INSERT INTO commitment_requests VALUES(?,?,?,?)", (key, digest, target, version))
        return dict(id=target, version=version)


def daily_postings(conn, day):
    return [
        dict(p, amount=str(-p["amount"]))
        for p in conn.execute(OUTFLOWS + " AND t.date=? ORDER BY t.id,p.id", (day,))
    ]
