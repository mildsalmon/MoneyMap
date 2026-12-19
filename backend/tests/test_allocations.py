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
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", original[:19])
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
    assert {a["id"] for a in data["expense_accounts"]} == {expense, interest}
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
    assert report(client)["plans"][0]["status"] == "pending_unmapped"
    assert report(client)["unallocated"] == "-5"
    commitments.save(client, commitments.schedule(**plan, account_id=bank, amount="4"))
    save(client, target("savings", a, version=1, commitment_ids=[plan["id"]]))
    assert report(client)["rows"]["savings"]["pending_planned"] == "4"
    assert report(client)["unallocated"] == "-9"
    save(client, target("investment", version=2, commitment_ids=[plan["id"]]))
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


def rule(client, source, destination, amount=30):
    response = client.post(
        "/api/rules",
        json=dict(
            description="배분",
            from_account_id=source,
            to_account_id=destination,
            amount=amount,
            schedule="monthly:10",
            start_date="2026-01-10",
            end_date="2026-01-10",
        ),
    )
    assert response.is_success
    return response.json()["id"]


@pytest.mark.parametrize("split", [True, False])
def test_generated_outflows_survive_rule_deletion_but_not_transaction_reuse(
    client, monkeypatch, split
):
    from test_actual_rule_editing import at
    from test_transaction_edit import body, put

    at(monkeypatch, "2026-01-20")
    bank = test_api.make_account(client, "현금", "asset")
    cost = test_api.make_account(client, "식비", "expense")
    rule_id = rule(client, bank, cost)
    if not split:
        plan = commitments.confirm(client, commitments.report(client)["candidates"][0])
    (generated,) = client.post("/api/materialize").json()["transactions"]
    tx = detail(client, generated["id"])
    if split:
        change = body(tx)
        next(p for p in change["postings"] if p["amount"] > 0)["amount"] = 15
        change["postings"].append(
            dict(account_id=test_api.make_account(client, "외식", "expense"), amount=15)
        )
        assert put(client, tx, change).is_success
        plan = commitments.confirm(client, commitments.report(client)["candidates"][0])
    save(client, target("spending", commitment_ids=[plan["id"]]))
    assert report(client)["unallocated"] == "-30"
    assert client.delete(f"/api/rules/{rule_id}").is_success
    assert report(client)["unallocated"] == "-30"
    assert client.delete(f"/api/transactions/{tx['id']}").is_success
    assert report(client)["rows"]["spending"]["pending_planned"] == "30"
    assert rule(client, bank, cost) == rule_id
    (new,) = client.post("/api/materialize").json()["transactions"]
    assert new["id"] == tx["id"]
    assert report(client)["unallocated"] == "-60"


def apply_payment(client, plan, txn, amount, stage="payment"):
    (link,) = commitments.report(client, transaction_id=txn)["postings"]
    return commitments.save(
        client,
        dict(
            **plan,
            request_id=str(uuid4()),
            stage=stage,
            transaction_id=txn,
            transaction_version=link["transaction_version"],
            posting_id=link["posting_id"],
            allocated_amount=str(amount),
        ),
    )


def choose_alias(client, kind, *, duplicate=False):
    group = next(
        g
        for g in commitments.report(client)["candidates"]
        if any(o["kind"] == kind for o in g["options"])
    )
    if duplicate:
        assert {"recurring_rule", "installment"} <= {
            o["kind"] for o in group["options"]
        }
    picked = next(o for o in group["options"] if o["kind"] == kind)
    return commitments.save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month="2026-01",
            token=group["token"],
            source_key=picked["key"],
        ),
    )


def installment_case(client):
    import test_installments as installments

    a = installments.setup(client)
    installments.purchase(
        client,
        a,
        date="2025-12-15",
        principal=60,
        months=2,
        first_due_date="2026-01-10",
    )
    item = installments.plans(client)[0]["installments"][0]
    return a, item["id"]


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("distinct", "0"),
        ("shared", "20"),
        ("prepaid", "20"),
        ("rule", "10"),
        ("alias_prepaid", "20"),
    ],
)
def test_correlate_installment_and_schedule_credits(client, mode, expected):
    import test_installments as installments

    a, item = installment_case(client)

    def pay(amount):
        return installments.transaction(
            client, a["card"], a["cash"], amount, date="2026-01-10"
        )

    def assign(tx, amount):
        result = installments.allocate(client, tx, [(item, amount)])
        assert result.is_success, result.text

    if mode == "rule":
        rule(client, a["cash"], a["card"])
    if mode == "alias_prepaid":
        rule(client, a["cash"], a["card"], 20)
    if mode in ("prepaid", "alias_prepaid"):
        tx = pay(10)
        assign(tx, 10)
    kind = "recurring_rule" if mode in ("rule", "alias_prepaid") else "installment"
    plan = choose_alias(client, kind)
    save(client, target("debt_principal", a["card"]))
    if mode == "rule":
        assign(pay(20), 20)
    elif mode != "alias_prepaid":
        if mode != "prepaid":
            tx = pay(10)
            assign(tx, 10)
        if mode == "distinct":
            apply_payment(client, plan, pay(20), 20)
        else:
            apply_payment(client, plan, tx, 10)
    result = report(client)
    if mode == "alias_prepaid":
        assert result["rows"]["debt_principal"]["actual"] == "10"
    assert result["rows"]["debt_principal"]["pending_planned"] == expected
    assert result["unallocated"] == "-30"


def test_manual_outflow_is_not_a_deposit_and_transfers_balance(client, monkeypatch):
    from test_actual_rule_editing import at

    at(monkeypatch, "2026-01-20")
    a, b = [test_api.make_account(client, name, "asset") for name in ["저축", "증권"]]
    save(client, target("savings", a))
    save(client, target("investment", b))
    rent = commitments.save(client, commitments.schedule(account_id=a))
    data = report(client)
    assert data["plans"][0]["status"] == "pending_unmapped"
    assert data["rows"]["savings"]["pending_planned"] == "0"
    save(client, target("spending", commitment_ids=[rent["id"]]))
    data = report(client)
    assert data["rows"]["spending"]["pending_planned"] == "30"
    assert data["rows"]["savings"]["pending_planned"] == "-30"
    save(client, target("spending", version=1))
    rule(client, a, b)
    commitments.confirm(client, commitments.report(client)["candidates"][0])
    data = report(client)
    assert data["rows"]["savings"]["pending_planned"] == "-30"
    assert data["rows"]["investment"]["pending_planned"] == "30"
    assert data["unallocated"] == "0"
    assert client.post("/api/materialize").json()["created"] == 1
    data = report(client)
    assert data["unallocated"] == "0"
    assert data["rows"]["investment"]["pending_planned"] == "0"
    assert data["rows"]["savings"]["actual"] == "-30"


@pytest.mark.parametrize("include_new_loan", [True, False])
def test_borrowing_and_refinancing_are_not_principal_payments(client, include_new_loan):
    bank = test_api.make_account(client, "통장", "asset")
    a, b = [
        test_api.make_account(client, name, "liability")
        for name in ["기존 대출", "신규 대출"]
    ]
    mapped = [a, b] if include_new_loan else [a]
    save(client, target("debt_principal", *mapped))
    transfer(client, bank, a, 100)
    transfer(client, a, bank, 5)
    transfer(client, a, b, 95)
    result = report(client)
    row = result["rows"]["debt_principal"]
    assert row["actual"] == row["average"] == "5"
    assert row["net"] == {str(k): "5" if k == a else "0" for k in mapped}
    assert result["unallocated"] == "-5"


@pytest.mark.parametrize("detached", [False, True])
def test_migrate_existing_occurrence_or_hold_unknown_source(monkeypatch, detached):
    from fastapi.testclient import TestClient
    from test_actual_rule_editing import at

    at(monkeypatch, "2026-01-20")
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:18])
        with TestClient(test_api.create_app(":memory:")) as c:
            bank = test_api.make_account(c, "통장", "asset")
            expense = test_api.make_account(c, "소비", "expense")
            rid = rule(c, bank, expense)
            receipt = commitments.confirm(c, commitments.report(c)["candidates"][0])
            assert c.post("/api/materialize").json()["created"] == 1
            if detached:
                assert c.delete(f"/api/rules/{rid}").is_success
            patch.undo()
            with closing(connect(c.app.state.db_path)) as db:
                init_db(db)
            if not detached:
                assert c.delete(f"/api/rules/{rid}").is_success
            save(c, target("spending", commitment_ids=[receipt["id"]]))
            data = report(c)
            assert data["unallocated"] == "-30"
            if detached:
                assert data["plans"][0]["status"] == "needs_review"
                receipt = commitments.save(
                    c,
                    commitments.schedule(
                        **receipt, title="변경한 월세", due_date="2026-01-15"
                    ),
                )
                after = report(c)
                assert after["plans"][0]["status"] == "needs_review"
                assert after["unallocated"] == "-30"
                tid = c.get("/api/transactions").json()[0]["id"]
                apply_payment(c, receipt, tid, 30)
                assert report(c)["plans"][0]["status"] == "confirmed"


def test_two_credit_legs_in_one_transaction_pay_distinct_amounts(client):
    import test_installments as installments

    a = installments.setup(client)
    other = test_api.make_account(client, "별도 출금", "asset")
    installments.purchase(
        client,
        a,
        date="2025-12-15",
        principal=60,
        months=2,
        first_due_date="2026-01-10",
    )
    item = installments.plans(client)[0]["installments"][0]
    plan = commitments.confirm(client, commitments.report(client)["candidates"][0])
    save(client, target("debt_principal", a["card"]))
    tx = client.post(
        "/api/transactions",
        json=dict(
            date="2026-01-10",
            description="분할 상환",
            postings=[
                dict(account_id=a["card"], amount=30),
                dict(account_id=a["cash"], amount=-10),
                dict(account_id=other, amount=-20),
            ],
        ),
    ).json()
    assert installments.allocate(client, tx["id"], [(item["id"], 10)]).is_success
    legs = commitments.report(client, transaction_id=tx["id"])["postings"]
    for leg in sorted(legs, key=lambda item: -int(item["amount"])):
        plan = commitments.save(
            client,
            dict(
                **plan,
                request_id=str(uuid4()),
                stage="payment",
                transaction_id=tx["id"],
                transaction_version=leg["transaction_version"],
                posting_id=leg["posting_id"],
                allocated_amount=leg["amount"],
            ),
        )
        assert report(client)["unallocated"] == "-30"


def test_confirmed_report_skips_candidate_generation(client, monkeypatch):
    from moneymap.adapters.sqlite import commitments as adapter

    def unexpected(*args):
        pytest.fail("월 배분표에서 전체 후보를 만들었습니다")

    monkeypatch.setattr(adapter, "candidates", unexpected)
    assert report(client)["plans"] == []


def test_v18_partial_installment_cannot_self_confirm_by_reusing_prepaid_amount(
    monkeypatch,
):
    import test_installments as installments
    from fastapi.testclient import TestClient

    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:18])
        with TestClient(test_api.create_app(":memory:")) as c:
            a, item = installment_case(c)
            tx = transfer(c, a["card"], a["cash"], 20)
            assert installments.allocate(c, tx["id"], [(item, 20)]).is_success
            plan = commitments.confirm(c, commitments.report(c)["candidates"][0])
            patch.undo()
            with closing(connect(c.app.state.db_path)) as db:
                init_db(db)
            save(c, target("debt_principal", a["card"]))
            data = report(c)
            assert data["plans"][0]["status"] == "needs_review"
            assert data["plans"][0]["amount"] == "10"
            assert data["unallocated"] == "-20"
            plan = commitments.save(
                c, commitments.schedule(**plan, title="수정", amount="10")
            )
            assert report(c)["plans"][0]["status"] == "needs_review"
            final = transfer(c, a["card"], a["cash"], 10)
            apply_payment(c, plan, final["id"], 10)
            result = report(c)
            assert result["plans"][0]["status"] == "confirmed"
            assert result["unallocated"] == "-30"


@pytest.mark.parametrize("edit_kind", ["rule", "transaction", "split", "mixed"])
def test_automatic_payment_must_match_confirmed_destination(
    client, monkeypatch, edit_kind
):
    from test_actual_rule_editing import at, edit
    from test_transaction_edit import body, put

    at(monkeypatch, "2026-01-20")
    bank = test_api.make_account(client, "현금", "asset")
    cost = test_api.make_account(client, "월세", "expense")
    other = test_api.make_account(client, "예금", "asset")
    rule(client, bank, cost)
    commitments.confirm(client, commitments.report(client)["candidates"][0])
    if edit_kind == "rule":
        (cur,) = client.get("/api/rules").json()
        assert edit(
            client,
            cur,
            dict(
                description="배분",
                from_account_id=bank,
                to_account_id=other,
                amount=30,
                schedule="monthly:10",
                start_date="2026-01-10",
                end_date="2026-01-10",
            ),
        ).is_success
    (generated,) = client.post("/api/materialize").json()["transactions"]
    if edit_kind != "rule":
        tx = detail(client, generated["id"])
        change = body(tx)
        debit = next(p for p in change["postings"] if p["amount"] > 0)
        if edit_kind == "transaction":
            debit["account_id"] = other
        else:
            debit["amount"] = 15
            destination = (
                test_api.make_account(client, "관리비", "expense")
                if edit_kind == "split"
                else other
            )
            change["postings"].append(dict(account_id=destination, amount=15))
        assert put(client, tx, change).is_success
    result = report(client)
    (plan,) = result["plans"]
    if edit_kind == "split":
        assert (plan["status"], plan["amount"], result["unallocated"]) == (
            "confirmed",
            "0",
            "-30",
        )
    else:
        assert (plan["status"], plan["amount"]) == ("needs_review", "30")
        assert result["rows"]["spending"]["pending_planned"] == "0"


def assert_card_balance(client, *, spending, costs, principal, remaining, balance):
    result = report(client)
    debt = result["rows"]["debt_principal"]
    expenses = result["rows"]["spending"]
    assert debt["actual"] == debt["average"] == str(principal)
    assert debt["pending_planned"] == str(remaining)
    assert expenses["actual"] == str(spending)
    assert expenses["pending_planned"] == str(costs)
    assert result["plans"][0]["amount"] == str(remaining + costs)
    assert result["unallocated"] == str(balance)


@pytest.mark.parametrize("amount", [10, 30])
def test_installment_refund_reduces_pending_without_becoming_repayment(client, amount):
    import test_installments as installments

    a, item = installment_case(client)
    commitments.confirm(client, commitments.report(client)["candidates"][0])
    save(client, target("debt_principal", a["card"]))
    refund = transfer(client, a["card"], a["expense"], amount)
    assert report(client)["rows"]["debt_principal"]["actual"] == "0"
    assert installments.allocate(
        client, refund["id"], [(item, amount)], kind="refund"
    ).is_success
    assert_card_balance(
        client,
        spending=-amount,
        costs=0,
        principal=0,
        remaining=30 - amount,
        balance=2 * amount - 30,
    )


@pytest.mark.parametrize("cancel", [False, True])
def test_prebooked_interest_and_fee_are_never_principal(client, cancel):
    from test_installment_costs import split, statement_purchase

    a, item = statement_purchase(client, date="2025-12-15", first_due_date="2026-01-10")
    commitments.confirm(client, commitments.report(client)["candidates"][0])
    save(client, target("debt_principal", a["card"]))
    assert_card_balance(
        client, spending=0, costs=700, principal=0, remaining=10000, balance=-10700
    )
    charge = transfer(client, a["interest"], a["card"], 600)
    assert split(client, charge["id"], "charge", item, interest=600).is_success
    assert_card_balance(
        client, spending=600, costs=100, principal=0, remaining=10000, balance=-10700
    )
    if cancel:
        reversal = transfer(client, a["card"], a["interest"], 200)
        assert split(
            client,
            reversal["id"],
            "charge_refund",
            item,
            interest=200,
            interest_charge_id=charge["id"],
        ).is_success
        assert_card_balance(
            client,
            spending=400,
            costs=100,
            principal=0,
            remaining=10000,
            balance=-10500,
        )
    interest = 400 if cancel else 600
    payment = transfer(client, a["card"], a["cash"], 10000 + interest)
    assert split(
        client,
        payment["id"],
        "billed_payment",
        item,
        amount=10000,
        interest=interest,
        interest_charge_id=charge["id"],
    ).is_success
    assert_card_balance(
        client,
        spending=interest,
        costs=100,
        principal=10000,
        remaining=0,
        balance=-10100 - interest,
    )


def test_refund_and_cash_repayment_in_one_transaction(client):
    import test_installments as installments

    a, item = installment_case(client)
    plan = commitments.confirm(client, commitments.report(client)["candidates"][0])
    save(client, target("debt_principal", a["card"]))
    txn = client.post(
        "/api/transactions",
        json=dict(
            date="2026-01-10",
            description="일부 환불과 잔액 결제",
            postings=[
                dict(account_id=a["expense"], amount=-10),
                dict(account_id=a["cash"], amount=-20),
                dict(account_id=a["card"], amount=30),
            ],
        ),
    ).json()
    assert installments.allocate(
        client, txn["id"], [(item, 10)], kind="refund"
    ).is_success
    apply_payment(client, plan, txn["id"], 20)
    assert_card_balance(
        client, spending=-10, costs=0, principal=20, remaining=0, balance=-10
    )


def test_asset_purchase_refund_before_and_after_confirmation(client):
    import test_installments as installments

    a = installments.setup(client)
    asset = test_api.make_account(client, "구매 자산", "asset")
    installments.purchase(
        client,
        a,
        date="2025-12-15",
        principal=60,
        months=2,
        first_due_date="2026-01-10",
        debit_account_id=asset,
    )
    item = installments.plans(client)[0]["installments"][0]["id"]

    def refund():
        tx = transfer(client, a["card"], asset, 10)
        assert installments.allocate(
            client, tx["id"], [(item, 10)], kind="refund"
        ).is_success

    refund()
    commitments.confirm(client, commitments.report(client)["candidates"][0])
    save(client, target("debt_principal", a["card"]))
    assert_card_balance(
        client, spending=0, costs=0, principal=0, remaining=20, balance=-20
    )
    refund()
    assert_card_balance(
        client, spending=0, costs=0, principal=0, remaining=10, balance=-10
    )


@pytest.mark.parametrize("explicit", [False, True])
def test_same_day_direct_fee_and_prebooked_interest(client, explicit):
    from test_installment_costs import split, statement_purchase

    a, item = statement_purchase(client, date="2025-12-15", first_due_date="2026-01-10")
    charge = transfer(client, a["interest"], a["card"], 600)
    assert split(client, charge["id"], "charge", item, interest=600).is_success
    plan = commitments.confirm(client, commitments.report(client)["candidates"][0])
    save(client, target("debt_principal", a["card"]))
    assert_card_balance(
        client, spending=600, costs=100, principal=0, remaining=10000, balance=-10700
    )
    txn = client.post(
        "/api/transactions",
        json=dict(
            date="2026-01-10",
            description="선기장 이자와 당일 수수료",
            postings=[
                dict(account_id=a["fee"], amount=100),
                dict(account_id=a["cash"], amount=-10700),
                dict(account_id=a["card"], amount=10600),
            ],
        ),
    ).json()
    if explicit:
        assert split(
            client,
            txn["id"],
            "billed_payment",
            item,
            amount=10000,
            interest=600,
            fee=100,
            interest_charge_id=charge["id"],
        ).is_success
    apply_payment(client, plan, txn["id"], 10700)
    assert_card_balance(
        client, spending=700, costs=0, principal=10000, remaining=0, balance=-10700
    )


@pytest.mark.parametrize("prepaid", [True, False])
def test_v18_review_compares_frozen_amount_to_statement_including_costs(
    monkeypatch, prepaid
):
    import test_installments as installments
    from fastapi.testclient import TestClient
    from test_installment_costs import statement_purchase

    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:18])
        with TestClient(test_api.create_app(":memory:")) as c:
            a, item = statement_purchase(
                c, date="2025-12-15", first_due_date="2026-01-10"
            )
            if not prepaid:
                commitments.confirm(c, commitments.report(c)["candidates"][0])
            tx = transfer(c, a["card"], a["cash"], 700)
            assert installments.allocate(c, tx["id"], [(item, 700)]).is_success
            if prepaid:
                commitments.confirm(c, commitments.report(c)["candidates"][0])
            patch.undo()
            with closing(connect(c.app.state.db_path)) as db:
                init_db(db)
            save(c, target("debt_principal", a["card"]))
            result = report(c)
            if prepaid:
                assert result["plans"][0]["status"] == "needs_review"
                assert result["unallocated"] == "-700"
            else:
                assert result["plans"][0]["status"] == "confirmed"
                assert_card_balance(
                    c,
                    spending=0,
                    costs=700,
                    principal=700,
                    remaining=9300,
                    balance=-10700,
                )


@pytest.mark.parametrize(
    "choice,split",
    [
        ("installment", None),
        ("planned", None),
        ("recurring_rule", None),
        ("unrelated", None),
        ("installment", "same"),
        ("installment", "two"),
        ("installment", "both_sides"),
        ("unrelated", "two"),
    ],
)
def test_v18_detached_rule_when_other_alias_was_chosen(monkeypatch, choice, split):
    from fastapi.testclient import TestClient
    from test_actual_rule_editing import at
    from test_transaction_edit import body, put

    at(monkeypatch, "2026-01-20")
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:18])
        with TestClient(test_api.create_app(":memory:")) as c:
            a, _ = installment_case(c)
            destination = (
                a["card"]
                if choice != "unrelated"
                else test_api.make_account(c, "다른 카드", "liability")
            )
            rid = rule(c, a["cash"], destination)
            if choice == "planned":
                sid = c.post(
                    "/api/scenarios",
                    json=dict(
                        name="계획", description="테스트", fork_date="2026-01-01"
                    ),
                ).json()["scenario"]["id"]
                assert c.post(
                    f"/api/scenarios/{sid}/planned-transactions",
                    json=dict(
                        scenario_version=1,
                        date="2026-01-10",
                        description="카드 결제",
                        postings=[
                            dict(account_id=a["card"], amount=30, currency="KRW"),
                            dict(account_id=a["cash"], amount=-30, currency="KRW"),
                        ],
                    ),
                ).is_success
            plan = choose_alias(
                c,
                choice if choice != "unrelated" else "installment",
                duplicate=choice != "unrelated",
            )
            (tx,) = c.post("/api/materialize").json()["transactions"]
            if split:
                current = detail(c, tx["id"])
                change = body(current)
                legs = change["postings"]
                next(p for p in legs if p["amount"] < 0)["amount"] = -10
                cash = (
                    a["cash"]
                    if split == "same"
                    else test_api.make_account(c, "다른 은행", "asset")
                )
                legs.append(dict(account_id=cash, amount=-20))
                if split == "both_sides":
                    next(p for p in legs if p["amount"] > 0)["amount"] = 15
                    legs.append(dict(account_id=destination, amount=15))
                assert put(c, current, change).is_success
            assert c.delete(f"/api/rules/{rid}").is_success
            patch.undo()
            with closing(connect(c.app.state.db_path)) as db:
                init_db(db)
            save(c, target("debt_principal", a["card"]))
            result = report(c)
            if choice == "unrelated":
                assert result["plans"][0]["status"] == "confirmed"
                assert result["rows"]["debt_principal"]["pending_planned"] == "30"
            else:
                assert result["plans"][0]["status"] == "needs_review"
                assert result["rows"]["debt_principal"]["pending_planned"] == "0"
                if not split:
                    apply_payment(c, plan, tx["id"], 30)
                    assert report(c)["plans"][0]["status"] == "confirmed"
            assert result["unallocated"] == "-30"


@pytest.mark.parametrize(
    "split_cash,other_card", [(False, False), (True, False), (True, True)]
)
def test_v18_detached_rule_with_statement_costs(monkeypatch, split_cash, other_card):
    from fastapi.testclient import TestClient
    from test_actual_rule_editing import at
    from test_installment_costs import statement_purchase
    from test_transaction_edit import body, put

    at(monkeypatch, "2026-01-20")
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:18])
        with TestClient(test_api.create_app(":memory:")) as c:
            a, _ = statement_purchase(c, date="2025-12-15", first_due_date="2026-01-10")
            rid = rule(c, a["cash"], a["card"], 10700)
            choose_alias(c, "installment", duplicate=True)
            (tx,) = c.post("/api/materialize").json()["transactions"]
            current = detail(c, tx["id"])
            change = body(current)
            card = (
                test_api.make_account(c, "다른 카드", "liability")
                if other_card
                else a["card"]
            )
            change["postings"] = [
                dict(account_id=a["cash"], amount=-10000 if split_cash else -10700),
                dict(account_id=card, amount=10000),
                dict(account_id=a["interest"], amount=600),
                dict(account_id=a["fee"], amount=100),
            ]
            if split_cash:
                change["postings"].append(dict(account_id=a["cash"], amount=-700))
            assert put(c, current, change).is_success
            assert c.delete(f"/api/rules/{rid}").is_success
            patch.undo()
            with closing(connect(c.app.state.db_path)) as db:
                init_db(db)
            save(c, target("debt_principal", a["card"]))
            result = report(c)
            if other_card:
                assert result["plans"][0]["status"] == "confirmed"
                assert result["rows"]["debt_principal"]["pending_planned"] == "10000"
                assert result["rows"]["spending"]["pending_planned"] == "700"
            else:
                assert result["plans"][0]["status"] == "needs_review"
                assert result["rows"]["debt_principal"]["pending_planned"] == "0"
                assert result["rows"]["spending"]["pending_planned"] == "0"
                assert result["unallocated"] == "-10700"


@pytest.mark.parametrize(
    "mode", ["auto", "linked", "both", "partial", "later", "settlement"]
)
def test_card_charge_without_billed_payment(client, monkeypatch, mode):
    from test_actual_rule_editing import at
    from test_installment_costs import split, statement_purchase

    at(monkeypatch, "2026-01-20")
    a, item = statement_purchase(client, date="2025-12-15", first_due_date="2026-01-10")
    generated = mode in ("auto", "both")
    if generated:
        rule(client, a["cash"], a["card"], 10700)
    plan = choose_alias(
        client,
        "recurring_rule" if mode == "both" else "installment",
        duplicate=generated,
    )
    save(client, target("debt_principal", a["card"]))
    charge = transfer(client, a["interest"], a["card"], 600)
    assert split(client, charge["id"], "charge", item, interest=600).is_success
    if generated:
        fee = transfer(client, a["fee"], a["card"], 100)
        assert split(client, fee["id"], "charge", item, fee=100).is_success
        (tx,) = client.post("/api/materialize").json()["transactions"]
        if mode == "both":
            apply_payment(client, plan, tx["id"], 10700)
        assert_card_balance(
            client, spending=700, costs=0, principal=10000, remaining=0, balance=-10700
        )
    else:
        amount = 5000 if mode == "partial" else 10600
        tx = transfer(
            client,
            a["card"],
            a["cash"],
            amount,
            day="2026-02-02" if mode == "later" else "2026-01-10",
        )
        apply_payment(
            client,
            plan,
            tx["id"],
            amount,
            stage="settlement" if mode == "settlement" else "payment",
        )
        if mode == "partial":
            held = report(client)
            assert held["plans"][0]["status"] == "needs_review"
            assert held["rows"]["debt_principal"]["actual"] == "0"
            assert split(
                client,
                tx["id"],
                "billed_payment",
                item,
                amount=4400,
                interest=600,
                interest_charge_id=charge["id"],
            ).is_success
            assert_card_balance(
                client,
                spending=600,
                costs=100,
                principal=4400,
                remaining=5600,
                balance=-10700,
            )
        elif mode == "later":
            assert_card_balance(
                client, spending=600, costs=100, principal=0, remaining=0, balance=-700
            )
            save(client, target("debt_principal", a["card"], month="2026-02"))
            feb = report(client, month="2026-02", months=2)
            assert feb["rows"]["debt_principal"]["actual"] == "10000"
            assert feb["rows"]["debt_principal"]["average"] == "5000"
        else:
            assert_card_balance(
                client,
                spending=600,
                costs=100,
                principal=10000,
                remaining=0,
                balance=-10700,
            )


@pytest.mark.parametrize("mode", ["split", "combined", "no_allocation", "other_card"])
def test_refund_to_another_account_preserves_principal(client, mode):
    import test_installments as installments

    a, item = installment_case(client)
    other = test_api.make_account(
        client, "환불처", "liability" if mode == "other_card" else "asset"
    )
    commitments.confirm(client, commitments.report(client)["candidates"][0])
    save(client, target("debt_principal", a["card"]))
    if mode == "split":
        transfer(client, other, a["expense"], 10)
        txn = transfer(client, a["card"], a["cash"], 30)
    else:
        txn = client.post(
            "/api/transactions",
            json=dict(
                date="2026-01-10",
                description="카드 결제와 다른 계정 환불",
                postings=[
                    dict(account_id=a["card"], amount=30),
                    dict(account_id=a["cash"], amount=-30),
                    dict(account_id=other, amount=10),
                    dict(account_id=a["expense"], amount=-10),
                ],
            ),
        ).json()
    if mode == "no_allocation":
        assert report(client)["rows"]["debt_principal"]["actual"] == "30"
    assert installments.allocate(client, txn["id"], [(item, 30)]).is_success
    assert_card_balance(
        client, spending=-10, costs=0, principal=30, remaining=0, balance=-20
    )


def test_payment_review_follows_posting_month_and_excludes_only_unconfirmed_values(
    client,
):
    from test_installment_costs import split, statement_purchase

    a, item = statement_purchase(client, date="2025-12-15", first_due_date="2026-01-10")
    plan = choose_alias(client, "installment")
    other = test_api.make_account(client, "다른 카드", "liability")
    for month in ["2026-01", "2026-02", "2026-03"]:
        save(client, target("debt_principal", a["card"], other, month=month))
    charge = transfer(client, a["interest"], a["card"], 600)
    assert split(client, charge["id"], "charge", item, interest=600).is_success
    payment = transfer(client, a["card"], a["cash"], 5000, day="2026-02-02")
    apply_payment(client, plan, payment["id"], 5000)
    jan = report(client)
    assert jan["plans"][0]["status"] == "needs_review"
    feb = report(client, month="2026-02", months=2)
    debt = feb["rows"]["debt_principal"]
    assert debt["status"] == "needs_review"
    assert debt["confirmed_months"] == 1
    assert debt["average"] == "0"
    assert feb["plans"] == []
    assert (
        feb["payment_reviews"]
        == jan["payment_reviews"]
        == [
            dict(
                status="needs_review",
                commitment_id=plan["id"],
                transaction_id=payment["id"],
                account_id=a["card"],
                bill_month="2026-01",
                payment_month="2026-02",
                amount="5000",
            )
        ]
    )
    single = report(client, month="2026-02", months=1)["rows"]["debt_principal"]
    assert single["confirmed_months"] == 0 and single["average"] is None
    assert single["account_averages"] == {str(a["card"]): None, str(other): "0"}
    transfer(client, other, a["cash"], 20, day="2026-02-05")
    transfer(client, a["card"], a["cash"], 60, day="2026-03-02")
    march = report(client, month="2026-03", months=3)
    row = march["rows"]["debt_principal"]
    assert march["payment_reviews"] == []
    assert row["confirmed_months"] == 2 and row["average"] == "30"
    assert row["account_averages"][str(a["card"])] == "30"
    assert split(
        client,
        payment["id"],
        "billed_payment",
        item,
        amount=4400,
        interest=600,
        interest_charge_id=charge["id"],
    ).is_success
    fixed = report(client, month="2026-02", months=2)
    assert fixed["payment_reviews"] == []
    restored = fixed["rows"]["debt_principal"]
    assert restored["status"] == "confirmed"
    assert restored["confirmed_months"] == 2 and restored["average"] == "2210"


@pytest.mark.parametrize(
    "first,amount,remaining_cost",
    [("interest", 600, 100), ("fee", 100, 600), ("interest", 250, 450)],
)
def test_scheduled_direct_cost_matches_statement_once(
    client, first, amount, remaining_cost
):
    from test_installment_costs import split, statement_purchase

    a, item = statement_purchase(client, date="2025-12-15", first_due_date="2026-01-10")
    plan = choose_alias(client, "installment")
    save(client, target("debt_principal", a["card"]))
    tx = transfer(client, a[first], a["cash"], amount)
    plan = apply_payment(client, plan, tx["id"], amount)
    for allocated in (0, amount // 2, amount):
        if allocated:
            assert split(
                client, tx["id"], "payment", item, **{first: allocated}
            ).is_success
        assert_card_balance(
            client,
            spending=amount,
            costs=remaining_cost,
            principal=0,
            remaining=10000,
            balance=-10700,
        )
    other = "fee" if first == "interest" else "interest"
    direct = 100 if other == "fee" else 600
    next_tx = transfer(client, a[other], a["cash"], direct)
    apply_payment(client, plan, next_tx["id"], direct)
    assert_card_balance(
        client,
        spending=amount + direct,
        costs=remaining_cost - direct,
        principal=0,
        remaining=10000,
        balance=-10700,
    )


@pytest.mark.parametrize(
    "component,expense,applied,cost_pending,balance",
    [
        ("interest", 800, 600, 100, -10900),
        ("interest", 600, 250, 450, -11050),
        ("fee", 200, 100, 600, -10800),
    ],
)
def test_partial_schedule_allocation_of_direct_cost(
    client, component, expense, applied, cost_pending, balance
):
    from test_installment_costs import split, statement_purchase

    a, item = statement_purchase(client, date="2025-12-15", first_due_date="2026-01-10")
    plan = choose_alias(client, "installment")
    save(client, target("debt_principal", a["card"]))
    tx = transfer(client, a[component], a["cash"], expense)
    apply_payment(client, plan, tx["id"], applied)
    for assigned in (0, applied // 2, applied):
        if assigned:
            assert split(
                client, tx["id"], "payment", item, **{component: assigned}
            ).is_success
        data = report(client)
        assert data["payment_reviews"] == []
        assert data["plans"][0]["status"] == "confirmed"
        assert_card_balance(
            client,
            spending=expense,
            costs=cost_pending,
            principal=0,
            remaining=10000,
            balance=balance,
        )


def test_unmatched_expense_holds_only_schedule_not_card_principal(client):
    from test_installment_costs import statement_purchase

    a, _ = statement_purchase(client, date="2025-12-15", first_due_date="2026-01-10")
    plan = choose_alias(client, "installment")
    save(client, target("debt_principal", a["card"]))
    tx = transfer(client, a["expense"], a["cash"], 600)
    apply_payment(client, plan, tx["id"], 600)
    data = report(client)
    assert data["plans"][0]["status"] == "needs_review"
    assert data["payment_reviews"] == []
    assert data["rows"]["debt_principal"]["status"] == "confirmed"
    assert data["rows"]["debt_principal"]["confirmed_months"] == 1


def test_scheduled_multiple_direct_costs_with_partial_principal(client):
    from test_installment_costs import split, statement_purchase

    a, item = statement_purchase(client, date="2025-12-15", first_due_date="2026-01-10")
    plan = choose_alias(client, "installment")
    save(client, target("debt_principal", a["card"]))
    fee = transfer(client, a["fee"], a["cash"], 100)
    plan = apply_payment(client, plan, fee["id"], 100)
    tx = client.post(
        "/api/transactions",
        json=dict(
            date="2026-01-10",
            description="원금 일부와 이자 납부",
            postings=[
                dict(account_id=a["interest"], amount=600),
                dict(account_id=a["cash"], amount=-4600),
                dict(account_id=a["card"], amount=4000),
            ],
        ),
    ).json()
    apply_payment(client, plan, tx["id"], 4600)
    assert_card_balance(
        client, spending=700, costs=0, principal=4000, remaining=6000, balance=-10700
    )
    assert split(
        client, tx["id"], "payment", item, amount=2000, interest=300
    ).is_success
    assert_card_balance(
        client, spending=700, costs=0, principal=4000, remaining=6000, balance=-10700
    )
