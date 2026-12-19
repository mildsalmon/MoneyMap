from uuid import uuid4

import pytest
import test_api
import test_commitments as obligations
from test_allocations import transfer
from test_transaction_edit import detail

client = test_api.client


def report(client, **kwargs):
    options = dict(dict(start="2026-01-01", end="2026-01-31"), **kwargs)
    response = client.get("/api/expense-review", params=options)
    assert response.is_success, response.text
    return response.json()


def save(client, body, status=200):
    response = client.post("/api/expense-review", json=body)
    assert response.status_code == status, response.text
    return response.json()


def setup(client):
    cash = test_api.make_account(client, "통장", "asset")
    card = test_api.make_account(client, "카드", "liability")
    a = test_api.make_account(client, "식비", "expense")
    b = test_api.make_account(client, "교통비", "expense")
    purchase = client.post(
        "/api/transactions",
        json=dict(
            date="2026-01-31",
            description="분할 구매",
            postings=[
                dict(account_id=a, amount=6),
                dict(account_id=b, amount=4),
                dict(account_id=card, amount=-10),
            ],
        ),
    )
    assert purchase.is_success, purchase.text
    return cash, card, a, b, detail(client, purchase.json()["id"])


def command(row, state, **extra):
    return dict(
        request_id=str(uuid4()),
        version=row["version"],
        change=dict(
            action="classify",
            posting_id=row["posting_id"],
            transaction_version=row["transaction_version"],
            state=state,
            reason="확인",
            **extra,
        ),
    )


def test_manual_status_union_and_refund_follow_live_posting(client):
    cash, card, a, b, purchase = setup(client)
    first, second = sorted(report(client)["rows"], key=lambda r: r["posting_id"])
    before = client.get("/api/balances").json()
    payload = command(first, "candidate")
    receipt = save(client, payload)
    save(client, command(second, "excluded"))
    assert save(client, payload) == receipt
    save(client, command(first, "excluded"), 409)
    summary = report(client)
    assert (
        summary["total"] == "10"
        and summary["candidate"] == "6"
        and summary["excluded"] == "4"
    )
    assert report(client, groups=[f"account:{a}", f"account:{a}"])["total"] == "6"
    assert report(client, basis="settlement")["total"] == "0"
    assert client.get("/api/balances").json() == before
    refund = transfer(client, card, a, 2, "2026-02-02")
    row = report(client, start="2026-02-01", end="2026-02-28")["rows"][0]
    save(
        client,
        command(
            row,
            "unknown",
            refund_for=dict(
                posting_id=first["posting_id"], transaction_version=purchase["version"]
            ),
        ),
    )
    assert report(client, end="2026-02-28")["candidate"] == "4"
    assert client.delete(f"/api/transactions/{purchase['id']}").is_success
    result = report(client, end="2026-02-28")
    assert result["candidate"] == "0" and result["unknown"] == "-2"
    assert result["rows"][0]["recheck"]
    assert result["rows"][0]["transaction_id"] == refund["id"]


def settle(client, purchase, cash, card, amount):
    bank = transfer(client, card, cash, amount, "2026-02-10")
    receipt = obligations.save(client, obligations.schedule(amount="10"))
    for txn, stage, allocated in [
        (purchase, "payment", 10),
        (bank, "settlement", amount),
    ]:
        (posting,) = obligations.report(client, transaction_id=txn["id"])["postings"]
        receipt = obligations.save(
            client,
            dict(
                **receipt,
                request_id=str(uuid4()),
                stage=stage,
                transaction_id=txn["id"],
                transaction_version=txn["version"],
                posting_id=posting["posting_id"],
                allocated_amount=str(allocated),
            ),
        )
    return bank


def settlement_command(item, mode="direct", amounts=None):
    return dict(
        request_id=str(uuid4()),
        version=item["version"],
        change=dict(
            action="distribute",
            settlement_id=item["id"],
            token=item["token"],
            mode=mode,
            amounts=amounts or [],
        ),
    )


def test_settlement_dates_and_manual_distribution(client):
    cash, card, a, b, purchase = setup(client)
    first, second = sorted(report(client)["rows"], key=lambda r: r["posting_id"])
    save(client, command(first, "candidate"))
    save(client, command(second, "excluded"))
    bank = settle(client, purchase, cash, card, 10)

    def feb():
        return report(client, basis="settlement", start="2026-02-01", end="2026-02-28")

    result = feb()
    assert result["total"] == "0" and result["unassigned"] == "10"
    item = result["settlements"][0]
    amounts = [
        dict(posting_id=first["posting_id"], amount="6"),
        dict(posting_id=second["posting_id"], amount="4"),
    ]
    save(client, settlement_command(item, amounts=[dict(amounts[0], amount="7")]), 409)
    data = settlement_command(item, amounts=amounts)
    receipt = save(client, data)
    assert save(client, data) == receipt
    save(client, settlement_command(item, amounts=amounts), 409)
    result = feb()
    assert (
        result["total"],
        result["candidate"],
        result["excluded"],
        result["unassigned"],
    ) == ("10", "6", "4", "0")
    assert all(r["settled_on"] == bank["date"] for r in result["rows"])
    assert report(client, basis="settlement")["total"] == "0"
    assert client.delete(f"/api/transactions/{purchase['id']}").is_success
    assert feb()["settlements"][0]["recheck"] and feb()["total"] == "0"


def test_partial_settlement_proportional_largest_remainder(client):
    cash, card, a, b, purchase = setup(client)
    settle(client, purchase, cash, card, 4)

    def feb():
        return report(client, basis="settlement", start="2026-02-01", end="2026-02-28")

    item = feb()["settlements"][0]
    save(client, settlement_command(item, "proportional"))
    assert [r["amount"] for r in feb()["rows"]] == ["2", "2"]
    assert feb()["unknown"] == "4"


def test_unlinked_settlement_does_not_inherit_charge_date_or_status(client):
    cash, card, a, b, purchase = setup(client)
    bank = transfer(client, card, cash, 10, "2026-02-10")
    result = report(client, basis="settlement", start="2026-02-01", end="2026-02-28")
    assert result["total"] == "0"
    assert [(r["transaction_id"], r["amount"]) for r in result["unlinked"]] == [
        (bank["id"], "10")
    ]
    assert report(client)["rows"][0]["unsettled"] == "6"


def test_expense_review_backup_and_restore(tmp_path):
    from contextlib import closing
    from unittest.mock import patch
    import pytest
    from moneymap.adapters.sqlite import connect, database, init_db
    from moneymap.adapters.sqlite.expense_review_migration import migrate_expense_review

    old = database.MIGRATIONS[: database.MIGRATIONS.index(migrate_expense_review)]

    def fail(conn):
        migrate_expense_review(conn)
        raise RuntimeError("interrupted")

    with closing(connect(str(tmp_path / "source.db"))) as conn:
        with patch.object(database, "MIGRATIONS", old):
            init_db(conn)
        with (
            patch.object(database, "MIGRATIONS", (*old, fail)),
            pytest.raises(RuntimeError, match="interrupted"),
        ):
            init_db(conn)
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='expense_review'"
        ).fetchone()
    (backup,) = (tmp_path / "backups").glob("migration-*.db")
    with (
        closing(connect(str(backup))) as source,
        closing(connect(str(tmp_path / "restore.db"))) as restored,
    ):
        source.backup(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == len(old)
        init_db(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("SELECT * FROM expense_review").fetchall() == []
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []


def test_classification_invalidates_on_transaction_edit_and_rejects_stale_and_invalid_links(
    client,
):
    from test_transaction_edit import body, put

    cash, card, a, b, purchase = setup(client)
    first = report(client)["rows"][0]
    payload = command(first, "candidate")
    save(client, payload)
    changed = dict(payload, change=dict(payload["change"], reason="다른 승인"))
    save(client, changed, 409)
    assert put(client, purchase, body(purchase, description="수정")).is_success
    result = report(client)
    assert result["candidate"] == "0" and result["rows"][0]["recheck"]
    save(client, command(first, "candidate"), 409)
    transfer(client, card, a, 7, "2026-02-02")
    row = report(client, start="2026-02-01", end="2026-02-28")["rows"][0]
    save(
        client,
        command(
            row,
            "unknown",
            refund_for=dict(
                posting_id=first["posting_id"], transaction_version=purchase["version"]
            ),
        ),
        409,
    )
    save(client, command(result["rows"][0], "candidate"))
    save(
        client,
        command(
            row,
            "unknown",
            refund_for=dict(
                posting_id=first["posting_id"],
                transaction_version=result["rows"][0]["transaction_version"],
            ),
        ),
        409,
    )
    assert report(client, end="2026-02-28")["candidate"] == "6"


def test_category_and_account_union_counts_each_posting_once(client):
    from test_living_categories import category

    cash, card, a, b, purchase = setup(client)
    dining = category(client, "외식")
    response = client.post(
        "/api/transactions",
        json=dict(
            date="2026-01-02",
            description="추가 구매",
            postings=[
                dict(account_id=a, amount=3, category_id=dining),
                dict(account_id=b, amount=5, category_id=dining),
                dict(account_id=cash, amount=-8),
            ],
        ),
    )
    assert response.is_success, response.text
    result = report(client, groups=[f"account:{a}", f"category:{dining}"])
    assert result["total"] == "14" and len(result["rows"]) == 3
    assert report(client, groups=[f"category:{dining}"])["total"] == "8"


def test_change_received_is_not_a_payment_method(client):
    bank, card, cost, _, _ = setup(client)
    response = client.post(
        "/api/transactions",
        json=dict(
            date="2026-01-02",
            description="거스름돈",
            postings=[
                dict(account_id=cost, amount=8),
                dict(account_id=bank, amount=2),
                dict(account_id=card, amount=-10),
            ],
        ),
    )
    assert response.is_success, response.text
    row = next(r for r in report(client)["rows"] if r["description"] == "거스름돈")
    assert row["methods"] == ["카드"]


def test_restoring_a_replaced_link_does_not_revive_reassigned_shares(client):
    cash, card, a, b, purchase = setup(client)
    first, second = sorted(report(client)["rows"], key=lambda r: r["posting_id"])
    save(client, command(first, "candidate"))
    save(client, command(second, "excluded"))
    a1, a2, a3 = [transfer(client, card, cash, 5, "2026-02-10") for i in range(3)]
    receipt = obligations.save(client, obligations.schedule(amount="10"))

    def change(txn, stage, allocated, old=None):
        nonlocal receipt
        (posting,) = obligations.report(client, transaction_id=txn["id"])["postings"]
        receipt = obligations.save(
            client,
            dict(
                **receipt,
                request_id=str(uuid4()),
                stage=stage,
                transaction_id=txn["id"],
                transaction_version=txn["version"],
                posting_id=posting["posting_id"],
                allocated_amount=str(allocated),
                replace_id=old,
            ),
        )

    change(purchase, "payment", 10)
    change(a1, "settlement", 5)
    change(a2, "settlement", 5)

    def feb():
        return report(client, basis="settlement", start="2026-02-01", end="2026-02-28")

    s1, s2 = feb()["settlements"]
    amounts = [dict(posting_id=first["posting_id"], amount="5")]
    save(client, settlement_command(s1, amounts=amounts))
    stale = feb()["settlements"][0]
    change(a3, "settlement", 5, s1["id"])
    assert feb()["total"] == "0"
    save(client, settlement_command(s2, amounts=amounts))
    change(a1, "settlement", 5, s1["id"])
    result = feb()
    assert result["candidate"] == "5"
    assert result["settlements"][0]["recheck"]
    assert result["unassigned"] == "5"
    save(client, settlement_command(stale, amounts=[]), 409)


@pytest.fixture
def exchange_source(client):
    from contextlib import closing
    from moneymap.adapters.sqlite import connect
    from test_fx import DAY, insert

    bank = test_api.make_account(client, "은행", "asset")
    expense = test_api.make_account(client, "원화에서달러로환전", "expense")
    with closing(connect(client.app.state.db_path)) as c, c:
        tid = insert(c, [expense, bank], 14450, DAY)
        c.execute(
            """INSERT INTO transaction_import_provenance
            (txn_id,source_hash,source_file,source_row,raw_date,raw_description,raw_amount,raw_running_total,
            raw_left_type,raw_left_account,raw_right_type,raw_right_account)
            VALUES(?,?,'synthetic.csv',?,?, 'USD','14450','0','비용','원화에서달러로환전','자산','통장')""",
            (tid, "a" * 64, 2, DAY),
        )
    return bank, expense, tid


def convert_exchange(client, bank, tid):
    from test_fx import buy

    s = dict(transaction_id=tid, trade=buy(bank))
    p = client.post("/api/fx/legacy/preview", json=s).json()
    res = client.post(
        "/api/fx/legacy/apply", json=s | {"preview_hash": p["preview_hash"]}
    )
    assert res.is_success, res.text


def test_fx_conversion_removes_fill_link_and_preserves_fee(client, exchange_source):
    from test_fills import fill, save as add_fill
    from test_net_worth import close
    from test_fx import DAY

    bank, _, tid = exchange_source
    (posting,) = obligations.report(client, transaction_id=tid)["postings"]
    link = {k: posting[k] for k in ("posting_id", "transaction_id", "transaction_version")}
    add_fill(client, fill(bank, 1, "1", "14450", executed_at=DAY+"T10:00", link=link))
    convert_exchange(client, bank, tid)
    quote = dict(rate_date="2026-06-30", rate="1400", source="합성 명세", currency="USD")
    assert client.put("/api/fx/quotes", json=quote).is_success
    result = close(client, "2026-05", "2026-06")
    assert (result["change"], result["net_income"], result["other"]) == ("-100", "-100", "0")
    assert client.get("/api/fx/fills").json()["rows"][0]["needs_relink"]
    add_fill(client, fill(bank, 2, "1", "14450", executed_at=DAY+"T10:00", link=link), 409)


@pytest.mark.parametrize("stage_of_exchange", ["payment", "settlement"])
def test_reclassified_legacy(client, stage_of_exchange, exchange_source):
    from collections import Counter
    from contextlib import closing
    from moneymap.adapters.sqlite import connect
    from moneymap.adapters.sqlite.cash_month import _credits

    bank, expense, tid = exchange_source
    purchase = detail(client, tid)
    a1, a2 = [transfer(client, expense, bank, 7225, "2026-06-12") for i in range(2)]
    receipt = obligations.save(client, obligations.schedule(amount="14450"))
    other_stage = "payment" if stage_of_exchange == "settlement" else "settlement"
    for txn, stage, amount in [
        (purchase, stage_of_exchange, 14450),
        (a1, other_stage, 7225),
        (a2, other_stage, 7225),
    ]:
        (posting,) = obligations.report(client, transaction_id=txn["id"])["postings"]
        receipt = obligations.save(
            client,
            dict(
                **receipt,
                request_id=str(uuid4()),
                stage=stage,
                transaction_id=txn["id"],
                transaction_version=txn["version"],
                posting_id=posting["posting_id"],
                allocated_amount=str(amount),
            ),
        )

    def june():
        return report(client, basis="settlement", start="2026-06-01", end="2026-06-30")

    settlements = june()["settlements"]
    save(client, settlement_command(settlements[0], "proportional"))
    assert june()["total"] != "0"
    convert_exchange(client, bank, tid)
    result = june()
    assert result["total"] == "0"
    if stage_of_exchange == "settlement":
        assert result["settlements"] == []
        assert obligations.report(client)["rows"][0]["settled_total"] == "0"
        with closing(connect(client.app.state.db_path)) as conn:
            assert not _credits(conn, "2026-06-30", Counter())
    else:
        assert result["settlements"][0]["recheck"]
        assert result["unassigned"] == "14450"
    save(client, settlement_command(settlements[-1], "proportional"), 409)
