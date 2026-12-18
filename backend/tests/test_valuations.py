from contextlib import closing

import pytest
import test_api
from test_allocations import transfer

from moneymap.adapters.sqlite import connect, database, init_db

client = test_api.client


def save(client, account_id, amount, month="2026-01", status=200, **options):
    body = dict(account_id=account_id, month=month, amount=amount, version=0)
    res = client.post("/api/valuations", json={**body, **options})
    assert res.status_code == status, res.text
    return res.json()


def read(client, account_id, month="2026-01"):
    result = client.get(
        "/api/valuations", params=dict(account_id=account_id, month=month)
    )
    assert result.is_success, result.text
    return result.json()


def test_save_replace_and_replay_without_ledger_change(client):
    investment = test_api.make_account(client, "투자", "asset")
    before = client.get("/api/balances").json()
    first = save(client, investment, "130")
    assert first["version"] == 1
    save(client, investment, "128", version=1)
    assert save(client, investment, "130") == first
    save(client, investment, "123", status=409, version=1)
    row = read(client, investment)
    assert row["amount"] == "128" and row["version"] == 2 and row["include_cash"]
    assert not client.get("/api/transactions").json()
    assert client.get("/api/balances").json() == before


def test_migration_verified_backup_and_recovery(tmp_path, monkeypatch):
    prior = database.MIGRATIONS.index(database.migrate_valuations)
    migrations = database.MIGRATIONS

    def fail(db):
        migrations[prior](db)
        raise RuntimeError("interrupted")

    with closing(connect(str(tmp_path / "test.db"))) as conn:
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", migrations[:prior])
            init_db(conn)
        before = list(conn.iterdump())
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", (*migrations[:prior], fail))
            with pytest.raises(RuntimeError, match="interrupted"):
                init_db(conn)
        assert list(conn.iterdump()) == before
    (saved,) = (tmp_path / "backups").glob("migration-*.db")
    with (
        closing(connect(str(saved))) as backup,
        closing(connect(str(tmp_path / "restore.db"))) as restored,
    ):
        backup.backup(restored)
        assert list(restored.iterdump()) == before
        init_db(restored)
        init_db(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("SELECT * FROM valuations").fetchall() == []


def test_income_withdrawal_and_missing_base_are_distinct(client):
    account = test_api.make_account(client, "투자", "asset")
    bank = test_api.make_account(client, "은행", "asset")
    dividend = test_api.make_account(client, "배당", "income")
    transfer(client, account, bank, 25)
    receipt = transfer(client, account, dividend, 3)
    transfer(client, bank, account, 5)
    transfer(client, bank, account, 11, "2026-02-01")
    before = client.get("/api/transactions").json()
    save(client, account, "130")
    assert read(client, account)["performance"] is None
    save(client, account, "0", "2025-12")
    assert read(client, account)["performance"] == "110"
    save(client, account, "100", "2025-12", version=1)
    row = read(client, account)
    assert row["net_deposit"] == "20"
    assert row["performance"] == "10"
    assert row["realized"] == "3"
    assert row["valuation_gain"] == "7"
    assert row["sources"][1]["transaction_id"] == receipt["id"]
    save(client, account, "128", version=1, income_confirmed=False)
    changed = read(client, account)
    assert changed["performance"] == "8"
    assert changed["valuation_gain"] is None
    assert client.get("/api/transactions").json() == before


def test_cash_scope_precision_and_bad_inputs(client):
    account = test_api.make_account(client, "증권", "asset")
    debt = test_api.make_account(client, "대출", "liability")
    save(client, debt, "1", status=400)
    for amount in ["-1", "0.01", 0.5, True, str(2**63)]:
        save(client, account, amount, status=422)
    save(client, account, "100", status=422, cash_amount="10")
    save(client, account, "100", "2025-12")
    save(client, account, "9007199254740993", include_cash=False)
    assert read(client, account)["performance"] is None
    save(
        client,
        account,
        "9007199254740993",
        include_cash=False,
        cash_amount="20",
        version=1,
    )
    assert read(client, account)["performance"] == "9007199254740913"
    assert client.get("/api/valuations?month=0000-01&account_id=1").status_code == 422


def test_ambiguous_split_does_not_infer_transfer(client):
    fund = test_api.make_account(client, "연금", "asset")
    bank = test_api.make_account(client, "현금", "asset")
    income = test_api.make_account(client, "배당", "income")
    posted = client.post(
        "/api/transactions",
        json={
            "date": "2026-01-02",
            "description": "분할",
            "postings": [
                dict(account_id=a, amount=n)
                for a, n in [(fund, 10), (bank, 5), (income, -15)]
            ],
        },
    )
    assert posted.status_code == 201
    row = read(client, fund)
    assert row["net_deposit"] is None and row["sources"][0]["kind"] == "unknown"


def test_conversion_uses_explicit_rate_on_posting_day():
    from moneymap.adapters.sqlite.valuations import to_won

    assert to_won(-105, "USD", "1000") == -1050
    assert to_won(105, "USD", None) is None
    assert to_won(1, "XYZ", "10") is None
    assert to_won(0, "EUR", None) == 0


def test_oversized_account_id_is_rejected_before_query(client):
    response = client.get(f"/api/valuations?month=2026-01&account_id={2**63}")
    assert response.status_code == 422
