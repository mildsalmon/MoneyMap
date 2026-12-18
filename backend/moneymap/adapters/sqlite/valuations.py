from collections import defaultdict
from fractions import Fraction
from itertools import groupby

from moneymap.domain.allocation import recent_months
from moneymap.domain.fills import Holding
from moneymap.domain.fx import round_won
from moneymap.domain.money import MINOR_UNITS
from moneymap.domain.valuation import as_string, performance
from moneymap.domain.errors import DomainConflictError, DomainValidationError

from .common import _account_write


def _check_account(conn, account_id):
    row = conn.execute(
        """
        SELECT 1 FROM accounts a WHERE a.id=? AND a.type='asset'
        AND NOT a.is_system AND NOT a.is_overdraft AND NOT a.is_placeholder
        AND NOT EXISTS (SELECT 1 FROM accounts child WHERE child.parent_id=a.id)
        """,
        (account_id,),
    ).fetchone()
    if row is None:
        raise DomainValidationError("투자 자산을 기록할 개별 자산 계정을 선택하세요")


def save_valuation(conn, command):
    key = command.account_id, command.month
    receipt = dict(
        account_id=command.account_id, month=command.month, version=command.version + 1
    )
    payload = command.model_dump_json()
    with _account_write(conn):
        # The expected version identifies one write per account/month, even
        # when an earlier response is lost and a newer mark was already saved.
        previous = conn.execute(
            """
          SELECT payload FROM valuation_receipts WHERE account_id=? AND month=? AND version=?
        """,
            (*key, command.version),
        ).fetchone()
        if previous and previous["payload"] == payload:
            return receipt
        _check_account(conn, command.account_id)
        current = conn.execute(
            "SELECT version FROM valuations WHERE account_id=? AND month=?", key
        ).fetchone()
        if command.version != (current[0] if current else 0):
            raise DomainConflictError("평가액이 바뀌었습니다. 최신 금액을 확인하세요")
        conn.execute(
            """
          INSERT INTO valuations(account_id,month,amount,include_cash,cash_amount,income_confirmed,version)
          VALUES(?,?,?,?,?,?,?)
          ON CONFLICT(account_id,month) DO UPDATE SET amount=excluded.amount,
          include_cash=excluded.include_cash, cash_amount=excluded.cash_amount,
          income_confirmed=excluded.income_confirmed, version=excluded.version
        """,
            (
                *key,
                command.amount,
                command.include_cash,
                command.cash_amount,
                command.income_confirmed,
                receipt["version"],
            ),
        )
        conn.execute(
            "INSERT INTO valuation_receipts VALUES(?,?,?,?)",
            (*key, command.version, payload),
        )
    return receipt


def to_won(amount, currency, rate):
    if currency == "KRW" or amount == 0:
        return amount
    if not rate or currency not in MINOR_UNITS:
        return None
    value = round_won(
        Fraction(abs(amount), 10 ** MINOR_UNITS[currency]) * Fraction(rate)
    )
    return value if amount >= 0 else -value


def fill_earnings(conn, accounts, start, end):
    """Only replace a simple income/expense pair backed by an exact cash match.

    Rebuild the moving cost from the original quantities, including earlier
    buys. A stale reference is evidence to check, never confirmed income.
    """
    if not accounts:
        return {}
    holdings = defaultdict(Holding)
    result = {}
    rows = conn.execute("""
        SELECT f.*, p.amount, p.currency AS cash_currency, t.date, t.edit_version, q.rate,
          (SELECT count(*) FROM postings WHERE txn_id=t.id) AS leg_count,
          EXISTS (SELECT 1 FROM postings x JOIN accounts a ON a.id=x.account_id
                  WHERE x.txn_id=t.id AND a.type IN ('income','expense')) AS has_income
        FROM fills f
        LEFT JOIN transactions t ON t.id=f.transaction_id AND t.scenario_id=1 AND t.posted=1
          AND f.live_posting_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM postings x WHERE x.txn_id=t.id AND x.account_id=f.account_id)
        LEFT JOIN postings p ON p.id=f.live_posting_id AND p.txn_id=t.id AND p.account_id=f.account_id
        LEFT JOIN fx_quotes q ON q.currency=f.currency AND q.rate_date=t.date
        ORDER BY f.executed_at, f.sequence, f.id
    """)
    for row in rows:
        account, currency = row["account_id"], row["currency"]
        if account not in accounts:
            continue
        holding = holdings[account, row["symbol"], currency]
        realized = holding.apply(row)
        if not row["has_income"] or not start <= row["date"] <= end:
            continue
        key = row["transaction_id"]
        result[key] = None
        if (
            row["leg_count"] != 2
            or row["edit_version"] != row["transaction_version"]
            or currency != row["cash_currency"]
            or row["date"][:7] != row["executed_at"][:7]
        ):
            continue
        units = 10 ** MINOR_UNITS[currency]
        gross = Fraction(row["quantity"]) * Fraction(row["price"]) * units
        expected = (gross if row["side"] == "sell" else -gross) - row["fee"]
        if row["amount"] != expected:
            continue
        if currency == "KRW":
            result[key] = round_won(abs(realized)) * (-1 if realized < 0 else 1)
        else:
            result[key] = to_won(realized * units, currency, row["rate"])
    return result


def _sources(conn, account_id, month):
    fills = fill_earnings(conn, {account_id}, month + "-01", month + "-31")
    rows = conn.execute(
        """
        SELECT t.id, t.date, t.description, p.id AS posting_id, p.amount, p.account_id,
               p.currency, a.currency AS expected, a.type, q.rate
        FROM transactions t JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
        LEFT JOIN fx_quotes q ON q.currency=p.currency AND q.rate_date=t.date
        WHERE t.scenario_id=1 AND t.posted=1 AND t.date BETWEEN ? AND ?
          AND t.id IN (SELECT txn_id FROM postings WHERE account_id=?)
        ORDER BY t.date, t.id, p.id
    """,
        (month + "-01", month + "-31", account_id),
    )
    for txn_id, group in groupby(rows, key=lambda row: row["id"]):
        legs = list(group)
        own = [p for p in legs if p["account_id"] == account_id]
        other_types = {p["type"] for p in legs if p["account_id"] != account_id}
        first = own[0]
        amount = sum(p["amount"] for p in own)
        if any(p["currency"] != p["expected"] for p in legs):
            kind = "unknown"
        elif other_types <= {"asset", "liability", "equity"}:
            kind = "transfer"
        elif other_types <= {"income", "expense"}:
            kind = "earnings"
        else:
            # A split payment and an income leg cannot both be attributed
            # to this account simply because they share a transaction.
            kind = "unknown"
        yield dict(
            transaction_id=txn_id,
            posting_ids=[p["posting_id"] for p in own],
            date=first["date"],
            description=first["description"],
            kind=kind,
            fill_mismatch=txn_id in fills and fills[txn_id] is None,
            fill_earnings=as_string(fills.get(txn_id)),
            amount=str(amount),
            currency=first["currency"],
            rate=first["rate"],
            won=as_string(to_won(amount, first["currency"], first["rate"]))
            if kind != "unknown"
            else None,
        )


def valuation_report(conn, account_id, month):
    _check_account(conn, account_id)
    window = recent_months(month, 2)
    marks = {
        row["month"]: row
        for row in conn.execute(
            "SELECT * FROM valuations WHERE account_id=? AND month BETWEEN ? AND ?",
            (account_id, window[0], month),
        )
    }
    mark = marks.get(month)
    opening = marks.get(window[0]) if len(window) == 2 else None
    sources = list(_sources(conn, account_id, month))
    return dict(
        account_id=account_id,
        month=month,
        version=mark["version"] if mark else 0,
        amount=str(mark["amount"]) if mark else None,
        include_cash=bool(mark["include_cash"]) if mark else True,
        cash_amount=as_string(mark["cash_amount"]) if mark else None,
        income_confirmed=bool(mark["income_confirmed"]) if mark else True,
        sources=sources,
        **performance(opening, mark, sources),
    )
