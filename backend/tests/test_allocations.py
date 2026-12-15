import hashlib
import json
from contextlib import closing
from uuid import uuid4

import pytest
import test_api
import test_commitments as commitments
import test_salaries as salaries
from test_transaction_edit import detail

from moneymap.adapters.sqlite import connect, database, init_db

client = test_api.client


def test_allocation_target_migration_failure_restores_verified_v18(
    tmp_path, monkeypatch
):
    with closing(connect(str(tmp_path / "synthetic.db"))) as conn:
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:18])
            init_db(conn)
        conn.execute(
            "INSERT INTO accounts(name,type,position) VALUES('복구통장','asset',1)"
        )
        conn.commit()

        def fail_after_schema(db):
            original[18](db)
            raise RuntimeError("synthetic failure")

        original = database.MIGRATIONS
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", original[:18] + (fail_after_schema,))
            with pytest.raises(RuntimeError, match="synthetic failure"):
                init_db(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 18
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='allocation_targets'"
        ).fetchone()
    (saved,) = (tmp_path / "backups").glob("migration-*.db")
    manifest = json.loads(saved.with_suffix(".db.sha256.json").read_text())
    assert manifest["sha256"] == hashlib.sha256(saved.read_bytes()).hexdigest()
    with (
        closing(connect(str(saved))) as backup,
        closing(connect(str(tmp_path / "restore.db"))) as restored,
    ):
        backup.backup(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 18
        init_db(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 19
        assert restored.execute(
            "SELECT name FROM accounts WHERE name='복구통장'"
        ).fetchone()
        assert restored.execute("SELECT * FROM allocation_targets").fetchall() == []
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []


def target(purpose="savings", *accounts, **changes):
    return dict(
        dict(
            request_id=str(uuid4()),
            month="2026-01",
            purpose=purpose,
            target_amount="30",
            account_ids=list(accounts),
            version=0,
        ),
        **changes,
    )


def save(client, command, status=200):
    res = client.post("/api/allocations", json=command)
    assert res.status_code == status, res.text
    return res.json()


def test_receipts_validation_and_retained_mapping(client):
    bank = test_api.make_account(client, "저축", "asset")
    command = target("savings", bank)
    receipt = save(client, command)
    assert receipt["version"] == 1
    save(client, dict(command, month="2026-03"), 409)
    save(client, target(), 409)
    assert client.post(f"/api/accounts/{bank}/archive").is_success
    save(client, target("investment", bank), 400)
    save(client, target("savings", bank, version=1, target_amount="0"))
    assert save(client, command) == receipt
    for changes in [
        dict(target_ratio="30"),
        dict(target_amount=None),
        dict(target_amount=str(2**63)),
        dict(target_amount=None, target_ratio="1e2"),
        dict(target_amount=True),
    ]:
        save(client, target(**changes), 422)
    group = test_api.make_account(client, "그룹", "asset")
    test_api.make_child_account(client, "자녀", "asset", group)
    with closing(connect(client.app.state.db_path)) as conn:
        usd = conn.execute(
            "INSERT INTO accounts(name,type,currency,position) VALUES ('외화','asset','USD',10)"
        ).lastrowid
        conn.commit()
    for account in [group, usd, test_api.opening_account_id(client)]:
        save(client, target("investment", account), 400)


def transfer(client, debit, credit, amount, day="2026-01-03"):
    res = client.post(
        "/api/transactions",
        json=dict(
            date=day,
            description="검산",
            postings=[
                dict(account_id=debit, amount=amount),
                dict(account_id=credit, amount=-amount),
            ],
        ),
    )
    assert res.status_code == 201, res.text
    return detail(client, res.json()["id"])


def report(client, **options):
    res = client.get("/api/allocations", params=dict({"month": "2026-01"}, **options))
    assert res.is_success, res.text
    return res.json()


def test_monthly_allocation_and_partial_payment(client):
    bank, a, b, stock = [
        test_api.make_account(client, name, "asset")
        for name in ["통장", "A", "B", "증권"]
    ]
    debt = test_api.make_account(client, "대출", "liability")
    expense = test_api.make_account(client, "소비", "expense")
    interest = test_api.make_account(client, "이자", "expense")
    income = test_api.make_account(client, "급여", "income")
    salaries.save(
        client,
        salaries.statement(transfer(client, bank, income, 100), pay_month="2025-12"),
    )
    paid = transfer(client, a, bank, 25)
    transfer(client, bank, a, 5)
    transfer(client, b, a, 8)
    transfer(client, stock, bank, 10)
    transfer(client, debt, bank, 5)
    transfer(client, expense, bank, 31)
    transfer(client, bank, expense, 3)
    transfer(client, interest, bank, 2)
    plan = commitments.save(client, commitments.schedule(amount="29"))
    commitments.save(
        client,
        dict(
            **plan,
            stage="payment",
            request_id=str(uuid4()),
            transaction_id=paid["id"],
            transaction_version=paid["version"],
            posting_id=paid["postings"][1]["posting_id"],
            allocated_amount="25",
        ),
    )
    save(
        client,
        target(
            "savings",
            a,
            b,
            target_amount=None,
            target_ratio="30",
            commitment_ids=[plan["id"]],
        ),
    )
    save(client, target("investment", stock))
    save(client, target("debt_principal", debt))
    before = client.get("/api/transactions").json()
    data = report(client)
    assert data["salary"] == "100" and data["non_salary_income"] == "0"
    assert data["unallocated"] == "31"
    rows = data["rows"]
    assert [
        rows[p]["actual"] for p in ("spending", "investment", "debt_principal")
    ] == ["30", "10", "5"]
    s = rows["savings"]
    assert [
        s[k] for k in ("goal", "actual", "actual_ratio", "pending_planned", "remaining")
    ] == ["30", "20", "20", "4", "6"]
    assert s["net"] == {str(a): "12", str(b): "8"}
    assert client.get("/api/transactions").json() == before


def test_confirmed_zero_missing_conflicts_and_options(client):
    bank = test_api.make_account(client, "통장", "asset")
    a = test_api.make_account(client, "저축", "asset")
    income = test_api.make_account(client, "부수입", "income")
    transfer(client, a, bank, 20, "2025-12-02")
    transfer(client, bank, income, 15)
    save(client, target("savings", a, month="2025-12"))
    save(client, target("savings", a, target_amount=None, target_ratio="10"))
    row = report(client, months=3)["rows"]["savings"]
    assert row["average"] == "10" and row["confirmed_months"] == 2
    assert row["goal"] is None and row["actual_ratio"] is None
    assert report(client, income_basis="total_income")["rows"]["savings"]["goal"] == "2"
    assert (
        report(client, income_basis="total_income", rounding="floor")["rows"][
            "savings"
        ]["goal"]
        == "1"
    )
    transfer(client, a, bank, 5)
    plan = commitments.save(client, commitments.schedule(account_id=a, amount="4"))
    save(client, target("investment", a))
    data = report(client)
    assert (
        data["unallocated"] == "0" and data["plans"][0]["status"] == "pending_duplicate"
    )
    assert data["rows"]["savings"]["duplicates"] == [a]
    save(client, target("investment", version=1))
    assert report(client)["unallocated"] == "-9"
    for p in ["savings", "investment"]:
        save(
            client,
            target(
                p,
                version=report(client)["rows"][p]["version"],
                commitment_ids=[plan["id"]],
            ),
        )
    assert report(client)["plans"][0]["status"] == "pending_duplicate"


def test_derived_totals_beyond_signed_storage(client):
    from moneymap.domain.allocation import measures

    huge = 2**63
    assert measures(
        dict(target_amount=None, target_ratio="100"), huge, 0, huge, "half_up"
    )["goal"] == str(huge)
    ids = [
        commitments.save(client, commitments.schedule(amount=str(huge - 1)))["id"]
        for _ in range(2)
    ]
    save(client, target(commitment_ids=ids))
    data = report(client)
    assert data["unallocated"] == "-18446744073709551614"
    assert data["rows"]["savings"]["remaining"] == "-18446744073709551584"
    save(client, target("investment"))


def test_rule_destination_is_counted_once_after_materialization(client, monkeypatch):
    from test_actual_rule_editing import at

    at(monkeypatch, "2026-01-20")
    bank = test_api.make_account(client, "통장", "asset")
    expense = test_api.make_account(client, "월세", "expense")
    assert client.post(
        "/api/rules",
        json=dict(
            description="임차료",
            from_account_id=bank,
            to_account_id=expense,
            amount=7,
            schedule="monthly:10",
            start_date="2026-01-10",
            end_date="2026-01-10",
        ),
    ).is_success
    (group,) = commitments.report(client)["candidates"]
    commitments.confirm(client, group)
    assert report(client)["rows"]["spending"]["pending_planned"] == "7"
    assert client.post("/api/materialize").json()["created"] == 1
    data = report(client)
    assert data["unallocated"] == "-7"
    assert data["rows"]["spending"]["pending_planned"] == "0"


def test_fx_opening_and_scenarios_are_excluded(client):
    import test_fx
    from test_balance_history import insert

    bank = test_api.make_account(client, "통장", "asset")
    expense = test_api.make_account(client, "비용", "expense")
    save(client, target("savings", bank, month="2026-06"))
    assert client.post("/api/fx/trades", json=test_fx.cmd(test_fx.buy(bank))).is_success
    with closing(connect(client.app.state.db_path)) as conn:
        sid = conn.execute("INSERT INTO scenarios(name) VALUES('가상')").lastrowid
        insert(conn, [expense, bank], 8, "2026-06-20", scenario=sid)
        conn.commit()
    assert report(client, month="2026-06")["unallocated"] == "0"
    second = test_api.make_account(client, "초기", "asset")
    test_api.make_opening_balance(client, second, 35)
    month = test_api.TODAY.isoformat()[:7]
    save(client, target("investment", second, month=month))
    assert report(client, month=month)["rows"]["investment"]["actual"] == "0"


def test_snapshot_does_not_mix_new_ledger_or_updated_commitment(client):
    from moneymap.adapters.sqlite.allocations import allocation_report
    from moneymap.adapters.sqlite.salaries import salary_report

    bank = test_api.make_account(client, "월급 통장", "asset")
    income = test_api.make_account(client, "급여", "income")
    expense = test_api.make_account(client, "비용", "expense")
    tx = transfer(client, bank, income, 100)
    salaries.save(client, salaries.statement(tx))
    plan = commitments.save(client, commitments.schedule(amount="8"))
    save(client, target("spending", commitment_ids=[plan["id"]]))
    with closing(connect(client.app.state.db_path)) as reader:
        reader.execute("BEGIN")
        assert salary_report(reader, "deposit_month")["months"][0]["actual"] == "100"
        assert client.delete(f"/api/transactions/{tx['id']}").is_success
        transfer(client, expense, bank, 15)
        commitments.save(client, commitments.schedule(**plan, amount="3"))
        before = allocation_report(reader, "2026-01", "salary_only", "half_up", 1)
        assert before["unallocated"] == "92"
    after = report(client)
    assert after["salary"] == "0" and after["unallocated"] == "-18"


def test_storage_xor_and_request_guards(client):
    import sqlite3

    with closing(connect(client.app.state.db_path)) as conn:
        for pair in [
            (1, "30"),
            (None, None),
            (None, "abc"),
            (None, "1.2.3"),
            (None, "101"),
            (None, "100.000000000000000001"),
        ]:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """INSERT INTO allocation_targets(month,purpose,target_amount,target_ratio,version)
                    VALUES('2026-01','savings',?,?,1)""",
                    pair,
                )
    for params in [
        {"month": "0000-01"},
        {"month": "2026-13"},
        {"month": "2026-01", "months": 0},
        {"month": "2026-01", "rounding": "ceil"},
        {"month": "2026-01", "income_basis": "estimate"},
    ]:
        assert client.get("/api/allocations", params=params).status_code == 422
    save(client, target(target_amount=None, target_ratio="100.000000000000000001"), 422)
    save(client, target(account_ids=[1, 1]), 422)
    save(client, target(commitment_ids=[1234]), 400)
    assert report(client)["rows"]["savings"]["version"] == 0


def test_two_writers_and_replay(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    gate = Barrier(2)

    def submit(command):
        gate.wait()
        return client.post("/api/allocations", json=command).status_code

    with ThreadPoolExecutor(max_workers=2) as workers:
        command = target()
        assert list(workers.map(submit, [command, command])) == [200, 200]
        assert sorted(
            workers.map(submit, [target(version=1, target_amount=n) for n in (40, 50)])
        ) == [200, 409]
    assert report(client)["rows"]["savings"]["version"] == 2


def test_installment_payment_limits_frozen_pending(client):
    import test_installments as installments

    accounts = installments.setup(client)
    installments.purchase(
        client,
        accounts,
        date="2025-12-15",
        principal=60,
        months=2,
        first_due_date="2026-01-10",
    )
    (group,) = commitments.report(client)["candidates"]
    commitments.confirm(client, group)
    save(client, target("debt_principal", accounts["card"]))
    assert report(client)["rows"]["debt_principal"]["pending_planned"] == "30"
    row = installments.plans(client)[0]["installments"][0]
    tid = installments.transaction(
        client, accounts["card"], accounts["cash"], 20, date="2026-01-10"
    )
    assert installments.allocate(client, tid, [(row["id"], 20)]).is_success
    result = report(client)
    assert result["rows"]["debt_principal"]["pending_planned"] == "10"
    assert result["unallocated"] == "-30"


def test_scheduled_transfer_within_same_purpose_is_neutral(client):
    a, b = [test_api.make_account(client, name, "asset") for name in ["저축A", "저축B"]]
    save(client, target("savings", a, b))
    assert client.post(
        "/api/rules",
        json=dict(
            description="이동",
            from_account_id=a,
            to_account_id=b,
            amount=8,
            schedule="monthly:10",
            start_date="2026-01-10",
            end_date="2026-01-10",
        ),
    ).is_success
    (group,) = commitments.report(client)["candidates"]
    commitments.confirm(client, group)
    assert report(client)["unallocated"] == "0"
