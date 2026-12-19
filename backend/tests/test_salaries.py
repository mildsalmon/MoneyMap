import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

import pytest

from moneymap.adapters.sqlite import connect, database, init_db
from moneymap.domain.salary import composition, monthly
from test_api import client, make_account, make_opening_balance
from test_transaction_edit import body, detail, put


def test_salary_migration_failure_restores_verified_v16(tmp_path, monkeypatch):
    with closing(connect(str(tmp_path / "synthetic.db"))) as conn:
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:16])
            init_db(conn)
        conn.execute("INSERT INTO accounts(name,type,position) VALUES('복구통장','asset',1)")
        conn.commit()

        def fail_after_schema(db):
            original[16](db)
            raise RuntimeError("synthetic failure")

        original = database.MIGRATIONS
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", original[:16] + (fail_after_schema,))
            with pytest.raises(RuntimeError, match="synthetic failure"):
                init_db(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 16
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='salaries'").fetchone()
    saved, = (tmp_path / "backups").glob("migration-*.db")
    manifest = json.loads(saved.with_suffix(".db.sha256.json").read_text())
    assert manifest["sha256"] == hashlib.sha256(saved.read_bytes()).hexdigest()
    with closing(connect(str(saved))) as backup, closing(connect(str(tmp_path / "restore.db"))) as restored:
        backup.backup(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 16
        init_db(restored)
        assert restored.execute("SELECT name FROM accounts WHERE name='복구통장'").fetchone()
        assert restored.execute("SELECT * FROM salaries").fetchall() == []
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []


def test_composition_and_months_use_only_live_deposits():
    assert composition([{"amount": 120, "kind": "earning"}, {"amount": 20, "kind": "deduction"}], 95) == {
        "earnings": "120", "deductions": "20", "net": "100", "difference": "-5"}
    rows = [
        {"pay_month": "2025-12", "deposit_month": "2025-12", "actual": "90"},
        {"pay_month": "2026-01", "deposit_month": "2026-02", "actual": "100"},
        {"pay_month": "2026-01", "deposit_month": "2026-01", "actual": "10"},
        {"pay_month": "2026-01", "deposit_month": None, "actual": None},
    ]
    assert monthly(rows, "pay_month")[0] == {"month": "2026-01", "actual": "110", "delta": "20"}
    assert monthly(rows, "deposit_month")[0] == {"month": "2026-02", "actual": "100", "delta": "90"}


@pytest.fixture
def deposit(client):
    bank = make_account(client, "급여조회통장", "asset")
    income = make_account(client, "급여", "income")

    def create(amount=100, day="2026-02-01"):
        created = client.post("/api/transactions", json={
            "date": day, "description": "급여", "postings": [
                {"account_id": bank, "amount": amount}, {"account_id": income, "amount": -amount}]})
        assert created.status_code == 201, created.text
        return detail(client, created.json()["id"])

    return create


def statement(tx, **changes):
    return {**dict(request_id=str(uuid4()), version=0, pay_month="2026-01", currency="KRW",
                   transaction_id=tx["id"], transaction_version=tx["version"],
                   posting_id=tx["postings"][0]["posting_id"],
                   items=[dict(name="기본급", kind="earning", amount="120"),
                          dict(name="세금", kind="deduction", amount="20")]), **changes}


def save(client, command, status=200):
    response = client.post("/api/salaries", json=command)
    assert response.status_code == status, response.text
    return response.json()


def report(client, query=""):
    response = client.get("/api/salaries" + query)
    assert response.status_code == 200, response.text
    return response.json()


def test_salary_report_and_retries_leave_ledger_unchanged(client, deposit):
    prior = deposit(90, "2025-12-31")
    first = deposit()
    second = deposit(10, "2026-01-31")

    def snapshot():
        return [client.get("/api/" + path).json() for path in ("transactions", "balances")]

    before = snapshot()
    save(client, statement(prior, pay_month="2025-12"))
    command = statement(first)
    receipt = save(client, command)
    save(client, statement(second))
    assert save(client, command) == receipt
    save(client, statement(first), 409)
    result = report(client)
    assert result["months"][0] == dict(month="2026-01", actual="110", delta="20")
    row = next(r for r in result["rows"] if r["id"] == receipt["id"])
    assert row["net"] == "100" and row["difference"] == "0"
    assert report(client, "?axis=deposit_month")["months"][0]["actual"] == "100"
    assert report(client) == result
    assert snapshot() == before


def test_correction_deletion_rowid_reuse_and_explicit_relink(client, deposit):
    first = deposit()
    original = statement(first)
    receipt = save(client, original)
    edit = body(first)
    for posting in edit["postings"]:
        posting["amount"] = 95 if posting["amount"] > 0 else -95
    assert put(client, first, edit).status_code == 200
    row, = report(client)["rows"]
    assert row["difference"] == "-5" and row["actual"] == "95"
    assert client.delete(f'/api/transactions/{first["id"]}').is_success
    new = deposit()
    assert new["id"] == first["id"]
    result = report(client)
    row, = result["rows"]
    assert row["needs_relink"] and row["net"] == "100" and row["actual"] is None
    assert result["months"] == []
    save(client, statement(first), 409)
    relink = statement(new, **receipt)
    updated = save(client, relink)
    assert updated == dict(id=receipt["id"], version=2)
    save(client, statement(new, **receipt), 409)
    save(client, dict(relink, pay_month="2026-02"), 409)
    assert save(client, original) == receipt
    assert report(client)["rows"][0]["version"] == 2
    assert report(client)["months"][0]["actual"] == "100"


def test_only_actual_deposit_candidates_and_invalid_inputs(client, deposit):
    tx = deposit()
    choices = report(client, f'?transaction_id={tx["id"]}')["deposits"]
    assert [p["posting_id"] for p in choices] == [tx["postings"][0]["posting_id"]]
    save(client, statement(tx, posting_id=tx["postings"][1]["posting_id"]), 400)
    save(client, statement(tx, transaction_id=999), 400)
    save(client, statement(tx, currency="USD"), 422)
    save(client, statement(tx, pay_month="0000-01"), 422)
    for invalid in (0, -1, False, 0.5, "1e5", 2**63):
        save(client, statement(tx, items=[dict(name="급여", kind="earning", amount=invalid)]), 422)
    assert not report(client)["rows"]


def test_large_derived_difference_does_not_block_reads_or_writes(client, deposit):
    tx = deposit()
    deduction = dict(name="공제", kind="deduction", amount="9223372036854775707")
    save(client, statement(tx, items=[deduction]))
    edit = body(tx)
    for posting in edit["postings"]:
        posting["amount"] = 101 if posting["amount"] > 0 else -101
    assert put(client, tx, edit).status_code == 200
    for axis in ("pay_month", "deposit_month"):
        row, = report(client, "?axis=" + axis)["rows"]
        assert row["difference"] == "9223372036854775808"
    save(client, statement(deposit(10)))
    assert report(client)["months"][0]["actual"] == "111"


def test_individual_amount_limit_does_not_cap_totals(client, deposit):
    tx = deposit()
    receipt = save(client, statement(tx))
    before = report(client)
    huge = dict(name="지급", kind="earning", amount=str(2**63-1))
    update = statement(tx, items=[dict(huge, amount=str(2**63))], **receipt)
    save(client, update, 422)
    assert report(client) == before
    save(client, dict(update, items=[huge, huge]))
    assert report(client)["rows"][0]["net"] == "18446744073709551614"


def test_replaced_posting_with_identical_amount_is_not_relinked(client, deposit):
    tx = deposit()
    save(client, statement(tx))
    edit = body(tx)
    del edit["postings"][0]["posting_id"]
    assert put(client, tx, edit).is_success
    assert report(client)["rows"][0]["needs_relink"]
    assert report(client)["months"] == []


def test_two_deposit_legs_can_be_linked_independently(client, deposit):
    tx = deposit()
    edit = body(tx)
    edit["postings"][0]["amount"] = 60
    edit["postings"].append(dict(account_id=make_account(client, "추가통장", "asset"), amount=40))
    assert put(client, tx, edit).is_success
    current = detail(client, tx["id"])
    choices = report(client, f'?transaction_id={tx["id"]}')["deposits"]
    assert [c["amount"] for c in choices] == ["60", "40"]
    save(client, statement(tx), 409)
    save(client, statement(current))
    assert report(client)["months"][0]["actual"] == "60"
    save(client, statement(current, posting_id=choices[1]["posting_id"]))
    assert report(client)["months"][0]["actual"] == "100"


def test_forecast_and_opening_are_not_deposits(client, deposit):
    tx = deposit()
    scenario = client.post("/api/scenarios", json={"name": "계획", "fork_date": "2025-01-01"}).json()
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute("UPDATE transactions SET scenario_id=? WHERE id=?", (scenario["scenario"]["id"], tx["id"]))
        conn.commit()
    save(client, statement(tx), 400)
    assert report(client, f'?transaction_id={tx["id"]}')["deposits"] == []
    bank = make_account(client, "개시통장", "asset")
    make_opening_balance(client, bank, 100)
    opening = next(t for t in client.get("/api/transactions").json() if t["id"] != tx["id"])
    assert report(client, f'?transaction_id={opening["id"]}')["deposits"] == []


def test_month_gap_and_overflow():
    rows = [dict(pay_month="2025-12", actual="90"), dict(pay_month="2026-02", actual=str(2**63-1))]
    assert monthly(rows, "pay_month")[0]["delta"] is None
    result = monthly(rows + [dict(pay_month="2026-02", actual="100"),
                             dict(pay_month="2026-01", actual="1")], "pay_month")
    assert result[0] == dict(month="2026-02", actual="9223372036854775907", delta="9223372036854775906")


def test_concurrent_duplicate_and_competing_edits(client, deposit):
    tx = deposit()
    command = statement(tx)

    def race(commands):
        start = Barrier(2)

        def send(payload):
            start.wait(timeout=5)
            return client.post("/api/salaries", json=payload)

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(send, commands))

    responses = race([command, command])
    assert [r.status_code for r in responses] == [200, 200]
    receipt = responses[0].json()
    assert receipt == responses[1].json()
    responses = race([statement(tx, pay_month=month, **receipt) for month in ("2026-03", "2026-04")])
    assert sorted(r.status_code for r in responses) == [200, 409]
    result = report(client)
    row, = result["rows"]
    assert row["version"] == 2 and row["actual"] == "100"
    assert len(result["months"]) == 1


def test_available_deposits_only_in_month_and_not_already_linked(client, deposit):
    deposit(day="2026-01-31")
    paid = deposit()
    last = deposit(500, "2026-02-28")
    deposit(day="2026-03-01")
    url = "/api/salaries/deposits?month=2026-02"
    assert client.get(url).status_code == 200
    assert [p["transaction_id"] for p in client.get(url).json()] == [last["id"], paid["id"]]
    save(client, statement(paid))
    row, = client.get(url).json()
    assert row["amount"] == "500"
    assert row["account_path"] == "급여조회통장"
    assert row["account_id"] == last["postings"][0]["account_id"]
    assert report(client)["rows"][0]["account_id"] == row["account_id"]
    assert row["posting_id"] == last["postings"][0]["posting_id"]
    assert client.get("/api/salaries/deposits?month=2026-13").status_code == 422
    assert client.get("/api/salaries/deposits?month=0000-01").status_code == 422
