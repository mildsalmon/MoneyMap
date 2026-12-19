import hashlib
from collections import defaultdict

from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.salary import SalaryCommand, composition, monthly
from moneymap.domain.scenario import ACTUAL_SCENARIO_ID
from .common import _account_write


# Start with the selected postings. Otherwise SQLite can materialize every
# actual transaction before joining the much smaller statement list.
DEPOSITS = f"""
    SELECT p.id AS posting_id,t.id AS transaction_id,t.edit_version AS transaction_version,
           t.date,t.description,a.id AS account_id,a.name AS account,p.amount
    FROM postings p CROSS JOIN transactions t ON t.id=p.txn_id JOIN accounts a ON a.id=p.account_id
    WHERE t.posted=1 AND t.scenario_id={ACTUAL_SCENARIO_ID} AND p.amount>0 AND typeof(p.amount)='integer'
      AND a.type='asset' AND a.is_system=0 AND p.currency='KRW' AND a.currency=p.currency
      AND NOT EXISTS (SELECT 1 FROM postings other JOIN accounts b ON b.id=other.account_id
                      WHERE other.txn_id=t.id AND b.is_system=1)
      AND NOT EXISTS (SELECT 1 FROM fx_trades WHERE t.id=krw_txn OR t.id=native_txn OR t.id=legacy_txn)
"""


def _add_account_paths(conn, entries):
    if not entries:
        return
    paths = dict(conn.execute("""
        WITH RECURSIVE assets(id, path) AS (
            SELECT id, name FROM accounts WHERE type='asset' AND parent_id IS NULL
            UNION ALL
            SELECT a.id, assets.path || ' > ' || a.name
            FROM accounts a JOIN assets ON a.parent_id=assets.id
        )
        SELECT id, path FROM assets
    """))
    for entry in entries:
        entry["account_path"] = paths.get(entry["account_id"], entry["account"])


def salary_report(conn, axis, transaction_id=None):
    items = defaultdict(list)
    for item in conn.execute("SELECT * FROM salary_items ORDER BY salary_id,position"):
        items[item["salary_id"]].append({k: item[k] for k in ("name", "kind", "amount")})
    rows = []
    for record in conn.execute(f"""
        SELECT s.id,s.version,s.pay_month,s.transaction_id,s.posting_id,s.currency,
               d.date,d.description,d.account_id,d.account,d.amount,d.transaction_version
        FROM salaries s LEFT JOIN (
            {DEPOSITS} AND p.id IN (SELECT live_posting_id FROM salaries)
        ) d
          ON s.live_posting_id=d.posting_id AND s.transaction_id=d.transaction_id
        ORDER BY s.pay_month DESC,s.id DESC"""):
        row = dict(record)
        parts = items[row["id"]]
        actual = row.pop("amount")
        row.update(composition(parts, actual))
        row.update(items=[dict(i, amount=str(i["amount"])) for i in parts],
                   deposit_month=row["date"][:7] if row["date"] else None,
                   actual=str(actual) if actual is not None else None,
                   needs_relink=actual is None)
        rows.append(row)
    deposits = []
    if transaction_id:
        for deposit in conn.execute(DEPOSITS + " AND p.txn_id=? ORDER BY p.id", (transaction_id,)):
            deposits.append(dict(deposit, amount=str(deposit["amount"])))
    _add_account_paths(conn, rows + deposits)
    return dict(rows=rows, months=monthly(rows, axis), deposits=deposits)


def save_salary(conn, command: SalaryCommand):
    key = str(command.request_id)
    digest = hashlib.sha256(command.model_dump_json().encode()).hexdigest()
    with _account_write(conn):
        receipt = conn.execute("SELECT * FROM salary_requests WHERE request_id=?", (key,)).fetchone()
        if receipt:
            if receipt["payload_hash"] != digest:
                raise DomainConflictError("이미 다른 급여 저장에 사용한 요청 번호입니다")
            return dict(id=receipt["salary_id"], version=receipt["result_version"])
        deposit = conn.execute(DEPOSITS + " AND p.txn_id=? AND p.id=?",
                               (command.transaction_id, command.posting_id)).fetchone()
        if not deposit:
            raise DomainValidationError("실제 장부의 원화 자산 입금 분개를 선택하세요")
        if deposit["transaction_version"] != command.transaction_version:
            raise DomainConflictError("거래가 변경되었습니다. 입금을 다시 확인하세요")
        owner = conn.execute("SELECT id FROM salaries WHERE live_posting_id=?",
                             (command.posting_id,)).fetchone()
        if owner and owner["id"] != command.id:
            raise DomainConflictError("이미 연결된 입금입니다. 급여표를 다시 확인하세요")
        values = (command.pay_month, command.transaction_id, command.posting_id, command.posting_id)
        salary_id = command.id
        if salary_id is None:
            if command.version != 0:
                raise DomainConflictError("새 명세는 버전 0으로 저장하세요")
            salary_id = conn.execute("""INSERT INTO salaries
                (pay_month,transaction_id,posting_id,live_posting_id,currency,version)
                VALUES(?,?,?,?,'KRW',1)""", values).lastrowid
        else:
            changed = conn.execute("""UPDATE salaries SET pay_month=?,transaction_id=?,posting_id=?,
                live_posting_id=?,version=version+1 WHERE id=? AND version=?""",
                (*values, salary_id, command.version))
            if not changed.rowcount:
                raise DomainConflictError("급여 명세가 변경되었습니다. 최신 내용을 확인하세요")
            conn.execute("DELETE FROM salary_items WHERE salary_id=?", (salary_id,))
        conn.executemany("INSERT INTO salary_items VALUES(?,?,?,?,?)", (
            (salary_id, n, item.name, item.kind, item.amount) for n, item in enumerate(command.items)))
        version = command.version + 1
        conn.execute("INSERT INTO salary_requests VALUES(?,?,?,?)", (key, digest, salary_id, version))
        return dict(id=salary_id, version=version)


def available_deposits(conn, month):
    # Seek the month's transactions first, then apply the same eligibility checks as save.
    rows = conn.execute(DEPOSITS + """
        AND p.id IN (
            SELECT mp.id FROM transactions mt CROSS JOIN postings mp ON mp.txn_id=mt.id
            WHERE mt.scenario_id=? AND mt.date BETWEEN ? AND ?
        )
        AND NOT EXISTS (SELECT 1 FROM salaries WHERE live_posting_id=p.id)
        ORDER BY t.date DESC,t.id DESC,p.id
    """, (ACTUAL_SCENARIO_ID, month + "-01", month + "-31"))
    deposits = [dict(row, amount=str(row["amount"])) for row in rows]
    _add_account_paths(conn, deposits)
    return deposits
