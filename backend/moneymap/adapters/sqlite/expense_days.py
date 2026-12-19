import calendar
import datetime as dt
import re
import sqlite3
from collections import defaultdict

from moneymap.amounts_json import MAX_SAFE_INTEGER
from moneymap.domain import ACTUAL_SCENARIO_ID
from moneymap.domain.errors import DomainValidationError

from .krw_reporting import KRW_TRANSACTION

EXPENSE_TRANSACTION = f"""{KRW_TRANSACTION}
    AND NOT EXISTS (SELECT 1 FROM fx_trades f WHERE f.krw_txn=t.id
                    OR f.native_txn=t.id OR f.legacy_txn=t.id)
    AND NOT EXISTS (SELECT 1 FROM postings leg JOIN accounts a ON a.id=leg.account_id
                    WHERE leg.txn_id=t.id AND a.is_system=1)"""


def expense_accounts(
    conn: sqlite3.Connection, raw: str | None, *, descendants: bool
) -> set[int] | None:
    if raw is None:
        return None
    parts = raw.split(",")
    if not all(re.fullmatch(r"[1-9][0-9]{0,15}", part) for part in parts):
        raise DomainValidationError("비용 계정 번호를 확인하세요")
    selected = set(map(int, parts))
    children = defaultdict(list)
    eligible = set()
    for account_id, parent in conn.execute(
        "SELECT id,parent_id FROM accounts WHERE type='expense' AND currency='KRW' AND is_system=0"
    ):
        eligible.add(account_id)
        children[parent].append(account_id)
    if (
        len(selected) != len(parts)
        or max(selected) > MAX_SAFE_INTEGER
        or not selected <= eligible
    ):
        raise DomainValidationError("원화 비용 계정을 중복 없이 선택하세요")
    if descendants:
        pending = list(selected)
        while pending:
            for child in children[pending.pop()]:
                if child not in selected:
                    selected.add(child)
                    pending.append(child)
    return selected


def read_expense_days(
    conn: sqlite3.Connection, first: dt.date, today: dt.date, selected: set[int] | None
) -> dict:
    length = calendar.monthrange(first.year, first.month)[1]
    through = min(today, first.replace(day=length))
    transaction_ids = {
        first.replace(day=day).isoformat(): set() for day in range(1, length + 1)
    }
    amounts = dict.fromkeys(transaction_ids, 0)
    omitted = set()
    for row in conn.execute(
        f"""SELECT t.date, t.id, p.account_id, p.amount FROM transactions t
            JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
            WHERE t.scenario_id=? AND t.posted=1 AND t.date BETWEEN ? AND ?
              AND a.type='expense' AND {EXPENSE_TRANSACTION}""",
        (ACTUAL_SCENARIO_ID, first.isoformat(), through.isoformat()),
    ):
        if selected is not None and row["account_id"] not in selected:
            omitted.add(row["id"])
            continue
        transaction_ids[row["date"]].add(row["id"])
        amounts[row["date"]] += row["amount"]
    return {
        "month": first.isoformat()[:7],
        "currency": "KRW",
        "net_amount": str(sum(amounts.values())),
        "days": [
            {
                "date": date,
                "net_amount": str(amounts[date]) if ids else None,
                "transaction_count": len(ids),
                "has_entries": bool(ids),
                "partial_split": not ids.isdisjoint(omitted),
            }
            for date, ids in transaction_ids.items()
        ],
    }
