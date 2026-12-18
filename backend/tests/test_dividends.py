from uuid import uuid4

from test_api import client, make_account
from test_transaction_edit import detail


def entry(bank, **changes):
    return {
        **dict(
            request_id=str(uuid4()),
            version=0,
            account_id=bank,
            symbol="ABC",
            day="2026-02-02",
            currency="KRW",
            gross="20",
            tax="3",
            fee="1",
        ),
        **changes,
    }


def cash(client, bank, amount=15):
    other = make_account(client, "상대", "income")
    result = client.post(
        "/api/transactions",
        json=dict(
            date="2026-02-02",
            description="명세",
            postings=[
                dict(account_id=bank, amount=amount),
                dict(account_id=other, amount=-amount),
            ],
        ),
    )
    tx = detail(client, result.json()["id"])
    return dict(
        transaction_id=tx["id"],
        posting_id=tx["postings"][0]["posting_id"],
        transaction_version=tx["version"],
    )


def test_dividend_statement_is_not_an_extra_income(client):
    bank = make_account(client, "연금", "asset")
    link = cash(client, bank)
    command = entry(bank, link=link)
    path = "/api/fx/dividends"
    before = client.get("/api/transactions").json()
    saved = client.post(path, json=command)
    assert saved.status_code == 200, saved.text
    assert client.post(path, json=command).json() == saved.json()
    assert client.post(path, json=entry(bank, link=link)).status_code == 409
    (row,) = client.get(path).json()["rows"]
    assert (row["net"], row["difference"], row["won"]) == ("16", "-1", "16")
    assert client.get("/api/transactions").json() == before


def test_missing_rate_is_not_zero_and_months_are_split_by_currency(client):
    bank = make_account(client, "연금", "asset")
    path = "/api/fx/dividends"
    assert client.post(path, json=entry(bank, currency="JPY")).status_code == 200
    (row,) = client.get(path).json()["rows"]
    assert row["net"] == "16" and row["won"] is None
    for day in ["2026-02-01", "2026-02-02"]:
        assert client.put(
            "/api/fx/quotes",
            json=dict(currency="JPY", rate_date=day, rate="2", source="fixture"),
        ).is_success
        (row,) = client.get(path).json()["rows"]
        assert row["won"] == ("32" if day.endswith("02") else None)
    assert client.post(
        path, json=entry(bank, currency="USD", gross="2000", tax="300", fee="100")
    ).is_success
    assert (
        client.post(path, json=entry(bank, currency="USD", tax="999")).status_code
        == 422
    )
    assert len(client.get(path).json()["totals"]) == 2


def test_relink_after_correction_or_delete_and_request_replay(client):
    from test_transaction_edit import body, put

    bank = make_account(client, "연금", "asset")
    link = cash(client, bank)
    path = "/api/fx/dividends"
    original = entry(bank, link=link)
    saved = client.post(path, json=original).json()
    revised = entry(bank, link=link, gross="19", **saved)
    assert client.post(path, json=revised).is_success
    assert client.post(path, json=original).json() == saved
    assert client.post(path, json=entry(bank, **saved)).status_code == 409
    assert client.post(path, json=dict(original, gross="17")).status_code == 409
    tx = detail(client, link["transaction_id"])
    assert put(client, tx, body(tx, memo="정정")).is_success
    assert client.get(path).json()["rows"][0]["needs_relink"]
    assert client.post(path, json=entry(bank, link=link)).status_code == 409
    assert client.delete("/api/transactions/" + str(tx["id"])).is_success
    (row,) = client.get(path).json()["rows"]
    assert row["needs_relink"] and row["difference"] is None and row["gross"] == "19"


def test_recover_prior_ledger_from_verified_backup(tmp_path, monkeypatch):
    from contextlib import closing
    from moneymap.adapters.sqlite import database, connect, init_db
    from moneymap.adapters.sqlite.securities import migrate_dividends

    old = database.MIGRATIONS[: database.MIGRATIONS.index(migrate_dividends)]
    with closing(connect(str(tmp_path / "before.db"))) as db:
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", old)
            init_db(db)
        db.execute("INSERT INTO accounts(name,type,position) VALUES('복구','asset',1)")
        db.commit()
        init_db(db)
    (backup,) = (tmp_path / "backups").glob("migration-*.db")
    with closing(connect(str(backup))) as src, closing(connect(":memory:")) as restored:
        src.backup(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == len(old)
        init_db(restored)
        assert restored.execute(
            "SELECT name FROM accounts WHERE name='복구'"
        ).fetchone()
        assert not restored.execute("PRAGMA foreign_key_check").fetchall()
