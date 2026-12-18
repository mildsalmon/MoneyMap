"""Supplemental records never write to the journal. One explicit link per cash leg."""

import hashlib
from collections import defaultdict
from fractions import Fraction

from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.fx import round_won
from moneymap.domain.fills import Holding, display
from moneymap.domain.money import MINOR_UNITS
from .common import _account_write


def migrate_dividends(conn):
    conn.execute("""CREATE TABLE dividends(
        id INTEGER PRIMARY KEY, version INTEGER NOT NULL CHECK(version>0),
        account_id INTEGER NOT NULL REFERENCES accounts(id), symbol TEXT NOT NULL,
        currency TEXT NOT NULL, day TEXT NOT NULL,
        gross INTEGER NOT NULL CHECK(gross>0), tax INTEGER NOT NULL CHECK(tax>=0),
        fee INTEGER NOT NULL CHECK(fee>=0 AND fee<=gross-tax),
        transaction_id INTEGER, transaction_version TEXT, posting_id INTEGER,
        live_posting_id INTEGER UNIQUE REFERENCES postings(id) ON DELETE SET NULL
    )""")
    conn.execute("""CREATE TABLE security_requests(
        request_id TEXT PRIMARY KEY, digest TEXT NOT NULL, entry_id INTEGER NOT NULL, version INTEGER NOT NULL
    )""")


ASSETS = """SELECT a.id,a.name,a.currency FROM accounts a
WHERE a.type='asset' AND a.is_placeholder=0
AND NOT EXISTS(SELECT 1 FROM accounts c WHERE c.parent_id=a.id)"""
CASH = """SELECT p.id posting_id,p.txn_id transaction_id,t.edit_version transaction_version,
          t.date,t.description,p.amount,p.currency,p.account_id
          FROM postings p JOIN transactions t ON t.id=p.txn_id
          WHERE t.scenario_id=1 AND t.posted=1 AND typeof(p.amount)='integer'
          AND NOT EXISTS(SELECT 1 FROM fx_trades f WHERE t.id=f.krw_txn OR t.id=f.native_txn)
          AND NOT EXISTS(SELECT 1 FROM postings s JOIN accounts a ON a.id=s.account_id
            WHERE s.txn_id=t.id AND a.type='equity')"""


def accounts(conn):
    return [dict(r) for r in conn.execute(ASSETS + " ORDER BY a.name,a.id")]


def cash_options(conn, account, day):
    return [
        dict(r, amount=str(r["amount"]))
        for r in conn.execute(
            CASH + " AND p.account_id=? AND t.date=? ORDER BY p.id",
            (account, day.isoformat()),
        )
    ]


def _validate_link(conn, command, day, sign):
    link = command.link
    if not link:
        return
    leg = conn.execute(CASH + " AND p.id=?", (link.posting_id,)).fetchone()
    if not leg or any(leg[k] != v for k, v in link.model_dump().items()):
        raise DomainConflictError("원거래가 바뀌었습니다. 분개를 다시 확인하세요")
    if (
        leg["account_id"] != command.account_id
        or leg["amount"] * sign <= 0
        or leg["currency"] not in {command.currency, "KRW"}
        or (day and leg["date"] != day)
    ):
        raise DomainValidationError(
            "선택한 분개의 계정, 통화, 입출금 방향과 날짜를 확인하세요"
        )


def _save(conn, table, command, fields, sign, day=None, check=None):
    """Run under the writer lock. Only module-owned table and column names are interpolated."""
    key = str(command.request_id)
    digest = hashlib.sha256((table + command.model_dump_json()).encode()).hexdigest()
    with _account_write(conn):
        receipt = conn.execute(
            "SELECT * FROM security_requests WHERE request_id=?", (key,)
        ).fetchone()
        if receipt:
            if receipt["digest"] != digest:
                raise DomainConflictError("이미 다른 저장 요청에 사용한 번호입니다")
            return dict(id=receipt["entry_id"], version=receipt["version"])
        if not conn.execute(ASSETS + " AND a.id=?", (command.account_id,)).fetchone():
            raise DomainValidationError("자산의 말단 계정을 선택하세요")
        _validate_link(conn, command, day, sign)
        link = command.link
        posting = link.posting_id if link else None
        owner = conn.execute(
            f"SELECT id FROM {table} WHERE live_posting_id=?", (posting,)
        ).fetchone()
        if owner and owner[0] != command.id:
            raise DomainConflictError("이미 연결한 분개입니다")
        if posting is not None:
            other = "fills" if table == "dividends" else "dividends"
            if conn.execute(
                f"SELECT 1 FROM {other} WHERE live_posting_id=?", (posting,)
            ).fetchone():
                raise DomainConflictError("이미 다른 투자 기록에 연결한 분개입니다")
        fields.update(
            account_id=command.account_id,
            symbol=command.symbol,
            currency=command.currency,
            fee=command.fee,
            transaction_id=link.transaction_id if link else None,
            posting_id=posting,
            live_posting_id=posting,
            transaction_version=link.transaction_version if link else None,
        )
        entry = command.id
        if entry is None:
            if command.version:
                raise DomainConflictError("새 기록은 버전 0으로 저장하세요")
            entry = conn.execute(
                f"INSERT INTO {table}({','.join(fields)},version) VALUES({','.join('?' for _ in fields)},1)",
                tuple(fields.values()),
            ).lastrowid
        else:
            changed = conn.execute(
                f"UPDATE {table} SET {','.join(k + '=?' for k in fields)},version=version+1 WHERE id=? AND version=?",
                (*fields.values(), entry, command.version),
            )
            if not changed.rowcount:
                raise DomainConflictError(
                    "다른 곳에서 기록을 변경했습니다. 최신 기록을 다시 확인하세요"
                )
        if check:
            check(conn)
        version = command.version + 1
        conn.execute(
            "INSERT INTO security_requests VALUES(?,?,?,?)",
            (key, digest, entry, version),
        )
        return dict(id=entry, version=version)


def save_dividend(conn, command):
    return _save(
        conn,
        "dividends",
        command,
        dict(day=command.day.isoformat(), gross=command.gross, tax=command.tax),
        1,
        command.day.isoformat(),
    )


def records(conn, table, order, where="", args=()):
    for record in conn.execute(
        f"""SELECT e.*,a.name,t.date linked_day,t.description,p.amount actual,p.currency actual_currency
        FROM {table} e JOIN accounts a ON a.id=e.account_id
        LEFT JOIN transactions t ON t.id=e.transaction_id AND t.posted=1 AND t.scenario_id=1 AND t.edit_version=e.transaction_version
        LEFT JOIN postings p ON p.id=e.live_posting_id AND p.txn_id=t.id
        {where} ORDER BY {order}""",
        args,
    ):
        row = dict(record)
        row.pop("live_posting_id")
        row["fee"] = str(row["fee"])
        row["needs_relink"] = row["posting_id"] is not None and row["actual"] is None
        if row["actual"] is not None:
            row["actual"] = str(row["actual"])
        yield row


def dividends(conn):
    quotes = {
        (q["currency"], q["rate_date"]): q["rate"]
        for q in conn.execute("SELECT * FROM fx_quotes")
    }
    totals = defaultdict(lambda: dict(gross=0, tax=0, fee=0, net=0))
    rows = []
    for row in records(conn, "dividends", "e.day DESC,e.id DESC"):
        currency = row["currency"]
        rate = "1" if currency == "KRW" else quotes.get((currency, row["day"]))
        net = row["gross"] - row["tax"] - int(row["fee"])
        month = totals[row["day"][:7], currency]
        month["gross"] += row["gross"]
        month["tax"] += row["tax"]
        month["fee"] += int(row["fee"])
        month["net"] += net
        value = (
            round_won(net * Fraction(rate) / 10 ** MINOR_UNITS[currency])
            if rate
            else None
        )
        row.update(
            gross=str(row["gross"]),
            tax=str(row["tax"]),
            net=str(net),
            rate=rate,
            won=str(value) if value is not None else None,
            difference=str(int(row["actual"]) - net)
            if row["actual_currency"] == currency
            else None,
            difference_won=str(int(row["actual"]) - value)
            if currency != "KRW"
            and row["actual_currency"] == "KRW"
            and value is not None
            else None,
        )
        rows.append(row)
    return dict(
        rows=rows,
        accounts=accounts(conn),
        totals=[
            dict(month=m, currency=c, **{k: str(v) for k, v in amounts.items()})
            for (m, c), amounts in sorted(totals.items(), reverse=True)
        ],
    )


def migrate_fills(conn):
    conn.execute("""CREATE TABLE fills(
        id INTEGER PRIMARY KEY, version INTEGER NOT NULL CHECK(version>0),
        account_id INTEGER NOT NULL REFERENCES accounts(id), symbol TEXT NOT NULL,
        currency TEXT NOT NULL, executed_at TEXT NOT NULL, sequence INTEGER NOT NULL CHECK(sequence>0),
        side TEXT NOT NULL CHECK(side IN ('buy','sell')), quantity TEXT NOT NULL, price TEXT NOT NULL,
        fee INTEGER NOT NULL CHECK(fee>=0), transaction_id INTEGER, transaction_version TEXT, posting_id INTEGER,
        live_posting_id INTEGER UNIQUE REFERENCES postings(id) ON DELETE SET NULL
    )""")
    conn.execute("CREATE INDEX fills_by_time ON fills(account_id,executed_at,sequence)")


def portfolio(conn, account=None, through=None, *, history=False):
    holdings = defaultdict(Holding)
    rows = []
    where, args = ("", ())
    if account:
        where, args = (
            "WHERE e.account_id=? AND e.executed_at<=?",
            (account, through + "T23:59:59"),
        )
    previous = {}
    for row in records(conn, "fills", "e.executed_at,e.sequence,e.id", where, args):
        key = row["account_id"], row["symbol"], row["currency"]
        order = row["executed_at"], row["sequence"]
        if previous.get(key) == order:
            raise DomainConflictError("같은 종목과 체결 시각에 이미 사용한 순번입니다")
        previous[key] = order
        holding = holdings[key]
        realized = holding.apply(row)
        if history:
            row.update(
                remaining=display(holding.quantity),
                cost=display(holding.cost),
                average=display(holding.cost / holding.quantity)
                if holding.quantity
                else None,
                realized=display(realized),
                cumulative=display(holding.realized),
            )
            rows.append(row)
    return holdings, rows


def save_fill(conn, command):
    fields = {
        k: getattr(command, k)
        for k in ("executed_at", "sequence", "quantity", "price", "side")
    }
    # Corrections can change accounts and instruments. Revalidate both old and new streams.
    return _save(
        conn,
        "fills",
        command,
        fields,
        1 if command.side == "sell" else -1,
        check=portfolio,
    )


def fills(conn):
    _, rows = portfolio(conn, history=True)
    return dict(rows=rows[::-1], accounts=accounts(conn))


def positions_month(conn, preview):
    from moneymap.domain.positions_month import compare

    if not conn.execute(ASSETS + " AND a.id=?", (preview.account_id,)).fetchone():
        raise DomainValidationError("투자 계정을 확인하세요")
    day = preview.day.isoformat()
    holdings, _ = portfolio(conn, preview.account_id, day)
    quotes = {
        r["currency"]: r["rate"]
        for r in conn.execute(
            "SELECT currency,rate FROM fx_quotes WHERE rate_date=?", (day,)
        )
    }
    manual = None
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='valuations'"
    ).fetchone():
        manual = conn.execute(
            "SELECT amount,include_cash FROM valuations WHERE account_id=? AND month=?",
            (preview.account_id, preview.month),
        ).fetchone()
    return compare(holdings, preview, quotes, manual)
