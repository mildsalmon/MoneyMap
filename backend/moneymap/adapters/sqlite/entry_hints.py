from datetime import date
from itertools import chain
from sqlite3 import Connection

from moneymap.domain.entry_hints import EntryHints, recent_hints
from moneymap.domain.scenario import ACTUAL_SCENARIO_ID
from moneymap.domain.transaction_input import normalize_item_key

from .account_history import dated_accounts


def entry_hints(conn: Connection, memo: str, day: date) -> EntryHints:
    key = normalize_item_key(memo)
    if not key:
        return EntryHints([], [])
    rows = conn.execute(
        """SELECT p.account_id, c.category_id
           FROM transactions t INDEXED BY idx_txn_input_item
           JOIN postings p ON p.txn_id=t.id
           LEFT JOIN posting_living_categories c ON c.posting_id=p.id
           WHERE t.scenario_id=? AND t.posted=1 AND t.item_key=? AND t.date<=?
             AND t.entry_origin IN ('user','legacy_unknown') AND p.currency='KRW'
             AND NOT EXISTS (SELECT 1 FROM fx_trades f
                             WHERE f.krw_txn=t.id OR f.native_txn=t.id OR f.legacy_txn=t.id)
           ORDER BY t.date DESC, t.id DESC, p.id""",
        (ACTUAL_SCENARIO_ID, key, day.isoformat()),
    )
    first = rows.fetchone()
    if first is None:
        return EntryHints([], [])
    accounts, _ = dated_accounts(conn, day)
    return recent_hints(accounts, chain((first,), rows))
