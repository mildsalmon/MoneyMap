"""Bounded actual-ledger reads inside the request's existing read snapshot."""

from __future__ import annotations

import datetime
import sqlite3

from moneymap.amounts_json import preserve_posting_precision
from moneymap.domain import ACTUAL_SCENARIO_ID, Money, Posting, Transaction
from .balance_history import selected_balances_after
from .expense_days import EXPENSE_TRANSACTION

PAGE_SIZE = 100


class SqliteTransactionHistory:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def page(
        self,
        start: datetime.date,
        end: datetime.date,
        tag: str,
        page: int,
        account_id: int | None = None,
        include_descendants: bool = True,
        *,
        expense_ids: set[int] | None = None,
    ) -> dict:
        where = "t.scenario_id=? AND t.posted=1 AND t.date>=? AND t.date<=?"
        params: list[object] = [ACTUAL_SCENARIO_ID, start.isoformat(), end.isoformat()]
        if tag:
            # Drive the tag filter from matching IDs, not a per-row name lookup.
            where += (
                " AND t.id IN (SELECT tt.txn_id FROM tags g "
                "JOIN transaction_tags tt ON tt.tag_id=g.id WHERE g.name=?)"
            )
            params.append(tag)
        if expense_ids is not None:
            placeholders = ",".join("?" for _ in expense_ids)
            where += f""" AND {EXPENSE_TRANSACTION} AND t.id IN (
                SELECT txn_id FROM postings WHERE account_id IN ({placeholders}))"""
            params.extend(expense_ids)
        if account_id is not None:
            # Filter transaction IDs, not hydrated posting rows: retain the full
            # double-entry transaction and count transfers/split entries once.
            if include_descendants:
                where += """ AND t.id IN (
                  WITH RECURSIVE selected(id) AS (
                    SELECT id FROM accounts WHERE id=?
                    UNION SELECT a.id FROM accounts a JOIN selected s ON a.parent_id=s.id
                  ) SELECT p.txn_id FROM postings p WHERE p.account_id IN (SELECT id FROM selected)
                )"""
            else:
                where += " AND t.id IN (SELECT txn_id FROM postings WHERE account_id=?)"
            params.append(account_id)
        total = self.conn.execute(
            f"SELECT COUNT(*) FROM transactions t WHERE {where}", params
        ).fetchone()[0]
        total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, total_pages)
        result = dict(
            items=[],
            total=total,
            page=page,
            page_size=PAGE_SIZE,
            total_pages=total_pages,
        )
        if not total:
            return result
        rows = self.conn.execute(
            f"SELECT t.*, (SELECT f.id FROM fx_trades f WHERE f.krw_txn=t.id OR f.native_txn=t.id OR f.legacy_txn=t.id) fx_id FROM transactions t WHERE {where} "
            "ORDER BY t.date DESC,t.id DESC LIMIT ? OFFSET ?",
            [*params, PAGE_SIZE, (page - 1) * PAGE_SIZE],
        ).fetchall()
        # Limit transaction IDs FIRST; only these rows' postings/tags are hydrated.
        ids = [row["id"] for row in rows]
        placeholders = ",".join("?" for _ in ids)
        postings: dict[int, list[Posting]] = {tid: [] for tid in ids}
        tags: dict[int, list[str]] = {tid: [] for tid in ids}
        for row in self.conn.execute(
            f"SELECT txn_id,account_id,amount,currency FROM postings WHERE txn_id IN ({placeholders}) ORDER BY id",
            ids,
        ):
            postings[row["txn_id"]].append(
                Posting(
                    account_id=row["account_id"],
                    amount=Money(amount=row["amount"], currency=row["currency"]),
                    legacy_zero=row["amount"] == 0,
                )
            )
        for row in self.conn.execute(
            "SELECT tt.txn_id,g.name FROM transaction_tags tt JOIN tags g ON g.id=tt.tag_id "
            f"WHERE tt.txn_id IN ({placeholders}) ORDER BY g.name_key",
            ids,
        ):
            tags[row["txn_id"]].append(row["name"])
        result["items"] = [
            Transaction(
                id=row["id"],
                scenario_id=row["scenario_id"],
                date=row["date"],
                description=row["description"],
                memo=row["memo"],
                source_rule_id=row["source_rule_id"],
                postings=postings[row["id"]],
                tags=tags[row["id"]],
            ).model_dump(mode="json")
            | ({"fx_id": row["fx_id"]} if row["fx_id"] is not None else {})
            for row in rows
        ]
        if account_id is not None:
            balances = selected_balances_after(
                self.conn, ids, account_id, include_descendants
            )
            for item in result["items"]:
                item["balance_after"] = balances[item["id"]]
        if account_id is not None or expense_ids is not None:
            for item in result["items"]:
                preserve_posting_precision(item)
        return result
