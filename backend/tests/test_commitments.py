import hashlib
import json
from contextlib import closing
from uuid import uuid4

import pytest
import test_api
from test_transaction_edit import body, detail, put

from moneymap.adapters.sqlite import connect, database, init_db

client = test_api.client


def test_commitment_migration_failure_restores_verified_v17(tmp_path, monkeypatch):
    with closing(connect(str(tmp_path / "synthetic.db"))) as conn:
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:17])
            init_db(conn)
        conn.execute("INSERT INTO accounts(name,type,position) VALUES('복구통장','asset',1)")
        conn.commit()

        def fail_after_schema(db):
            original[17](db)
            raise RuntimeError("synthetic failure")

        original = database.MIGRATIONS
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS", original[:17] + (fail_after_schema,))
            with pytest.raises(RuntimeError, match="synthetic failure"):
                init_db(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 17
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='commitments'").fetchone()
    (saved,) = (tmp_path / "backups").glob("migration-*.db")
    manifest = json.loads(saved.with_suffix(".db.sha256.json").read_text())
    assert manifest["sha256"] == hashlib.sha256(saved.read_bytes()).hexdigest()
    with closing(connect(str(saved))) as backup, closing(connect(str(tmp_path / "restore.db"))) as restored:
        backup.backup(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 17
        init_db(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 18
        assert restored.execute("SELECT name FROM accounts WHERE name='복구통장'").fetchone()
        assert restored.execute("SELECT * FROM commitments").fetchall() == []
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []


def test_monthly_cash_and_overdue_are_independent():
    from moneymap.domain.commitment import monthly

    row = dict(
        amount="30",
        due_date="2026-01-10",
        settlement_date="2026-01-20",
        allocations=[dict(stage="payment", allocated_amount="30", needs_relink=False)],
    )
    result = monthly([row], "2026-01", "2026-01-11")
    assert result["overdue_total"] == result["unpaid_total"] == "0"
    assert result["cash"] == {"2026-01-20": "30"}
    row["allocations"].append(dict(stage="settlement", allocated_amount="20", needs_relink=False))
    assert monthly([row], "2026-01", "2026-01-11")["cash"] == {"2026-01-20": "10"}
    row["allocations"][0]["needs_relink"] = True
    row["settlement_date"] = "2026-01-31"
    result = monthly([row], "2026-02", "2026-02-01", "next_business_day")
    assert result["cash"] == {"2026-02-02": "10"} and not result["rows"]
    result = monthly([row], "2026-01", "2026-01-11")
    assert result["cash"] == {"2026-01-31": "10"} and result["overdue_total"] == "30"


def schedule(**changes):
    return {
        **dict(
            request_id=str(uuid4()),
            version=0,
            title="월세",
            amount="30",
            due_date="2026-01-10",
            settlement_date=None,
        ),
        **changes,
    }


def save(client, command, status=200):
    response = client.post("/api/commitments", json=command)
    assert response.status_code == status, response.text
    return response.json()


def report(client, **params):
    response = client.get("/api/commitments", params={"month": "2026-01", "as_of": "2026-01-11", **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_exact_manual_schedules_retry_and_weekend(client):
    command = schedule()
    receipt = save(client, command)
    assert save(client, command) == receipt
    save(client, dict(command, amount="31"), 409)
    save(client, schedule())
    assert report(client)["unscheduled_settlement_total"] == "60"
    assert report(client, weekend_rollover="next_business_day")["overdue_total"] == "0"
    assert report(client)["overdue_total"] == "60"
    save(client, schedule(**receipt, settlement_date="2026-01-20"))
    save(client, schedule(**receipt), 409)
    assert save(client, command) == receipt
    for amount in [0, -1, True, 1.1, str(2**63)]:
        save(client, schedule(amount=amount), 422)
    for _ in range(2):
        save(client, schedule(amount=str(2**63 - 1), settlement_date="2026-01-20"))
    save(client, schedule())
    assert report(client)["cash"] == {"2026-01-20": "18446744073709551644"}
    assert report(client)["unpaid_total"] == "18446744073709551704"


def test_payment_settlement_capacity_correction_delete_and_relink(client):
    from test_installments import setup, transaction

    a = setup(client)

    def charge():
        return transaction(client, a["expense"], a["card"], 30, date="2026-01-09")

    def link(receipt, tid, amount, stage="payment", **more):
        (posting,) = report(client, transaction_id=tid)["postings"]
        return dict(
            **receipt,
            request_id=str(uuid4()),
            stage=stage,
            transaction_id=tid,
            transaction_version=posting["transaction_version"],
            posting_id=posting["posting_id"],
            allocated_amount=str(amount),
            **more,
        )

    card = charge()
    bank = transaction(client, a["card"], a["cash"], 20, date="2026-01-20")
    before = [client.get("/api/" + path).json() for path in ("transactions", "balances")]
    receipt = save(client, schedule(settlement_date="2026-01-20"))
    payment = link(receipt, card, 30)
    receipt = save(client, payment)
    assert save(client, payment) == receipt
    result = report(client)
    assert result["overdue_total"] == "0" and result["cash"] == {"2026-01-20": "30"}
    save(client, link(receipt, bank, 21, "settlement"), 409)
    save(client, link(receipt, bank, 1), 409)
    save(client, schedule(**receipt, amount=29), 409)
    receipt = save(client, link(receipt, bank, 20, "settlement"))
    assert report(client)["cash"] == {"2026-01-20": "10"}
    assert before == [client.get("/api/" + path).json() for path in ("transactions", "balances")]
    other = save(client, schedule())
    save(client, link(other, card, 1), 409)
    tx = detail(client, card)
    assert put(client, tx, body(tx, description="정정")).status_code == 200
    assert client.delete(f"/api/transactions/{bank}").is_success
    new = charge()
    row = report(client)["rows"][0]
    assert row["paid_total"] == row["settled_total"] == "0"
    first, second = row["allocations"]
    assert first["needs_relink"] and second["needs_relink"] and second["live_posting_id"] is None
    save(client, link(receipt, new, 30, replace_id=first["id"]))
    row = report(client)["rows"][0]
    assert row["paid_total"] == "30"
    assert row["allocations"][0]["original_posting_id"] == payment["posting_id"]


def test_source_confirmation_suppresses_duplicate_but_not_manual(client):
    from test_installments import purchase, setup

    a = setup(client)
    purchase(client, a, date="2026-01-01", months=2, principal=60, first_due_date="2026-01-10")
    rule = client.post(
        "/api/rules",
        json=dict(
            description="청구",
            amount=30,
            from_account_id=a["cash"],
            to_account_id=a["card"],
            schedule="monthly:10",
            start_date="2026-01-10",
            end_date="2026-01-10",
        ),
    )
    assert rule.status_code == 201
    save(client, schedule())
    result = report(client)
    assert result["unpaid_total"] == "30"
    (group,) = result["candidates"]
    assert group["status"] == "pending_duplicate"
    assert {s["kind"] for s in group["options"]} == {"recurring_rule", "installment"}
    option = next(s for s in group["options"] if s["kind"] == "installment")
    command = dict(
        request_id=str(uuid4()), version=0, source_key=option["key"], month="2026-01", token=group["token"]
    )
    receipt = save(client, command)
    assert save(client, command) == receipt
    save(client, dict(command, request_id=str(uuid4())), 409)
    result = report(client)
    assert not result["candidates"] and result["unpaid_total"] == "60"
    assert result["rows"][1]["source_kind"] == "installment"
    assert report(client, month="2026-02")["candidates"][0]["status"] == "available"


def test_daily_picker_preserves_rule_origin(client):
    from test_installments import setup

    a = setup(client)
    rule = client.post(
        "/api/rules",
        json=dict(
            description="청구",
            amount=30,
            from_account_id=a["cash"],
            to_account_id=a["card"],
            schedule="monthly:10",
            start_date="2026-01-10",
            end_date="2026-01-10",
        ),
    ).json()
    assert client.post("/api/materialize").is_success
    (posting,) = client.get("/api/commitments/postings?day=2026-01-10").json()
    assert posting["source_rule_id"] == rule["id"] and posting["amount"] == "30"
    assert client.get("/api/commitments/postings?day=2026-01-09").json() == []
    (group,) = report(client)["candidates"]
    assert group["status"] == "available"


def test_source_rowid_reuse_and_plan_is_not_actual_cash(client):
    from test_installments import setup
    from test_scenario_lifecycle import create

    a = setup(client)
    rule = dict(
        description="비용",
        amount=30,
        from_account_id=a["cash"],
        to_account_id=a["expense"],
        schedule="monthly:10",
        start_date="2026-02-10",
        end_date="2026-02-10",
    )
    original = client.post("/api/rules", json=rule).json()
    sid = create(client)["id"]
    planned = client.post(
        f"/api/scenarios/{sid}/planned-transactions",
        json=dict(
            scenario_version=1,
            date="2026-02-10",
            description="예정",
            postings=[
                dict(account_id=a["cash"], amount=-30, currency="KRW"),
                dict(account_id=a["expense"], amount=30, currency="KRW"),
            ],
        ),
    )
    assert planned.status_code == 201, planned.text
    month = "2026-02"
    (group,) = report(client, month=month)["candidates"]
    assert {r["kind"] for r in group["options"]} == {"planned", "recurring_rule"}
    assert not client.get("/api/commitments/postings?day=2026-02-10").json()
    save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month=month,
            source_key=group["options"][0]["key"],
            token=group["token"],
        ),
    )
    assert client.delete(f"/api/rules/{original['id']}").is_success
    new = client.post("/api/rules", json=dict(rule, description="새 규칙")).json()
    assert original["id"] == new["id"]
    (fresh,) = report(client, month=month)["candidates"]
    assert fresh["options"][0]["title"] == "새 규칙"
    save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month=month,
            source_key=fresh["options"][0]["key"],
            token=fresh["token"],
        ),
    )
    assert report(client, month=month)["unpaid_total"] == "60"


def test_conflict_identifies_latest_month_after_move(client):
    receipt = save(client, schedule())
    save(client, schedule(**receipt, due_date="2026-02-28"))
    conflict = save(client, schedule(**receipt), 409)
    assert conflict["detail"]["due_date"] == "2026-02-28"
    assert (
        report(client, month="2026-03", weekend_rollover="next_business_day")["rows"][0]["display_due"]
        == "2026-03-02"
    )


def test_concurrent_links_cannot_spend_same_outflow_twice(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from test_installments import setup, transaction

    a = setup(client)
    tid = transaction(client, a["expense"], a["cash"], 30, date="2026-01-09")
    (p,) = report(client, transaction_id=tid)["postings"]
    targets = [save(client, schedule()) for _ in range(2)]
    barrier = Barrier(2)

    def allocate(receipt):
        barrier.wait(timeout=5)
        return client.post(
            "/api/commitments",
            json=dict(
                **receipt,
                stage="payment",
                request_id=str(uuid4()),
                transaction_id=tid,
                transaction_version=p["transaction_version"],
                posting_id=p["posting_id"],
                allocated_amount="20",
            ),
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(allocate, targets)) == [200, 409]
    assert report(client)["unpaid_total"] == "40"


def test_extreme_month_and_invalid_inputs(client):
    cash = test_api.make_account(client, "통장", "asset")
    expense = test_api.make_account(client, "비용", "expense")
    assert client.post(
        "/api/rules",
        json=dict(
            description="월세",
            amount=30,
            from_account_id=cash,
            to_account_id=expense,
            schedule="monthly:31",
            start_date="2026-01-01",
        ),
    ).is_success
    save(client, schedule(due_date="9999-12-31"))
    assert report(client, month="9999-12")["unpaid_total"] == "30"
    save(client, schedule(currency="USD"), 422)
    save(client, schedule(due_date="2026-02-29"), 422)
    assert client.get("/api/commitments?month=2026-13").status_code == 422
    assert client.get("/api/commitments?month=2026-01&weekend_rollover=invalid").status_code == 422


def card_rule(client, accounts, amount=30, **changes):
    command = dict(
        description="카드 청구",
        amount=amount,
        from_account_id=accounts["cash"],
        to_account_id=accounts["card"],
        schedule="monthly:10",
        start_date="2026-01-10",
        end_date="2026-02-10",
    )
    command.update(changes)
    response = client.post("/api/rules", json=command)
    assert response.status_code == 201, response.text
    return command


def confirm(client, group):
    return save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month="2026-01",
            token=group["token"],
            source_key=group["options"][0]["key"],
        ),
    )


def decide(client, mode):
    from test_installments import envelope, plans

    plan = plans(client)[0]
    response = client.put(
        f"/api/installments/{plan['id']}",
        json=envelope(client, projection_mode=mode, rule_signature=plan["current_rule_signature"]),
    )
    assert response.status_code == 200, response.text
    return plan["installments"][0]["id"]


@pytest.mark.parametrize(
    "mode,bill,paid,expected",
    [
        ("included", 50, 0, "50"),
        ("included", 30, 10, "30"),
        ("separate", 30, 0, "60"),
    ],
)
def test_bill_and_installment_use_saved_projection_decision(client, mode, bill, paid, expected):
    from test_installments import allocate, purchase, setup, transaction

    a = setup(client)
    card_rule(client, a, bill)
    purchase(client, a, date="2026-01-01", months=2, principal=60, first_due_date="2026-01-10")
    row = decide(client, mode)
    if paid:
        txn = transaction(client, a["card"], a["cash"], paid, date="2026-01-08")
        assert allocate(client, txn, [(row, paid)]).is_success
    groups = report(client)["candidates"]
    assert all(g["status"] == "available" for g in groups)
    for group in groups:
        confirm(client, group)
    result = report(client)
    assert result["unpaid_total"] == expected and not result["candidates"]


def test_materialized_occurrence_uses_ledger_before_edited_rule(client, monkeypatch):
    from test_actual_rule_editing import at, edit
    from test_installments import setup

    a = setup(client)
    original = card_rule(client, a)
    at(monkeypatch, "2026-01-20")
    assert client.post("/api/materialize").json()["created"] == 1
    (rule,) = client.get("/api/rules").json()
    assert edit(client, rule, dict(original, amount=50, description="수정 청구")).is_success
    (group,) = report(client)["candidates"]
    (option,) = group["options"]
    assert (option["amount"], option["title"]) == ("30", "카드 청구")
    (future,) = report(client, month="2026-02")["candidates"]
    assert future["options"][0]["amount"] == "50"
    receipt = confirm(client, group)
    (posting,) = client.get("/api/commitments/postings?day=2026-01-10").json()
    save(
        client,
        dict(
            **receipt,
            request_id=str(uuid4()),
            stage="payment",
            allocated_amount="30",
            **{k: posting[k] for k in ("transaction_id", "transaction_version", "posting_id")},
        ),
    )
    assert report(client)["unpaid_total"] == "0"


def test_confirm_long_title_and_edit_only_settlement_date(client):
    from test_installments import setup

    card_rule(client, setup(client), description="청" * 161)
    (group,) = report(client)["candidates"]
    receipt = confirm(client, group)
    (row,) = report(client)["rows"]
    assert row["title"] == "청" * 160
    save(client, schedule(**receipt, title=row["title"], settlement_date="2026-01-20"))
    assert report(client)["cash"] == {"2026-01-20": "30"}


def test_schedule_requires_live_krw_outflow_account_on_create_and_edit(client):
    bank = test_api.make_account(client, "통장", "asset")
    archived = test_api.make_account(client, "보관 통장", "asset")
    assert client.post(f"/api/accounts/{archived}/archive").is_success
    group = client.post("/api/accounts", json=dict(name="그룹", type="asset", is_placeholder=True)).json()[
        "id"
    ]
    with closing(connect(client.app.state.db_path)) as conn:
        usd = conn.execute(
            "INSERT INTO accounts(name,type,currency,position) VALUES ('외화','asset','USD',10)"
        ).lastrowid
        conn.commit()
    receipt = save(client, schedule(account_id=bank))
    for account in (usd, archived, group, 999999, test_api.opening_account_id(client)):
        save(client, schedule(account_id=account), 400)
        save(client, schedule(**receipt, account_id=account), 400)
    (row,) = report(client)["rows"]
    assert row["account_id"] == bank and row["version"] == 1


def test_changed_bill_signature_holds_uncovered_installment(client):
    from test_actual_rule_editing import edit
    from test_installments import purchase, setup

    a = setup(client)
    command = card_rule(client, a, 50)
    purchase(client, a, date="2026-01-01", months=2, principal=60, first_due_date="2026-01-10")
    decide(client, "included")
    (rule,) = client.get("/api/rules").json()
    assert edit(client, rule, dict(command, amount=20)).is_success
    groups = report(client)["candidates"]
    (held,) = [g for g in groups if g["status"] == "pending_duplicate"]
    assert held["options"][0]["kind"] == "installment" and held["needs_projection_decision"]
    save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month="2026-01",
            source_key=held["options"][0]["key"],
            token=held["token"],
        ),
        409,
    )
    decide(client, "separate")
    assert [g["status"] for g in report(client)["candidates"]] == ["available", "available"]


def test_included_plans_share_historical_capacity_even_after_rule_increase(client, monkeypatch):
    from test_actual_rule_editing import at, edit
    from test_installments import purchase, setup

    a = setup(client)
    command = card_rule(client, a)
    at(monkeypatch, "2026-01-20")
    assert client.post("/api/materialize").json()["created"] == 1
    (rule,) = client.get("/api/rules").json()
    assert edit(client, rule, dict(command, amount=60)).is_success
    for _ in range(2):
        purchase(client, a, date="2026-01-01", months=2, principal=60, first_due_date="2026-01-10")
        decide(client, "included")
    groups = report(client)["candidates"]
    assert sum(g["needs_projection_decision"] for g in groups) == 2
    (bill,) = [g for g in groups if g["status"] == "available"]
    assert bill["options"][0]["amount"] == "30"
    (future,) = report(client, month="2026-02")["candidates"]
    assert future["options"][0]["amount"] == "60"
