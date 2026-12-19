import hashlib
import json
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

import pytest
import test_api
import test_allocations as monthly
import test_transaction_edit as edit
from test_transaction_edit import detail

from moneymap.adapters.sqlite import connect, database, init_db

client = test_api.client


def command(debt, **changes):
    return dict(
        request_id=str(uuid4()),
        version=0,
        change=dict(
            dict(
                action="contract",
                name="합성 계약",
                account_id=debt,
                opening_principal="80",
                credit_limit="120",
            ),
            **changes,
        ),
    )


def save(client, payload, status=200):
    response = client.post("/api/loans", json=payload)
    assert response.status_code == status, response.text
    return response.json()


def change(client, receipt, action, status=200, **fields):
    return save(
        client,
        dict(**receipt, request_id=str(uuid4()), change=dict(action=action, **fields)),
        status,
    )


def link(transaction, account, amount, kind="regular_principal", **fields):
    posting = next(
        row for row in transaction["postings"] if row["account_id"] == account
    )
    return dict(
        transaction_id=transaction["id"],
        transaction_version=transaction["version"],
        posting_id=posting["posting_id"],
        allocated_amount=str(amount),
        kind=kind,
        **fields,
    )


def report(client, day="2026-01-31"):
    response = client.get("/api/loans", params=dict(as_of_date=day))
    assert response.is_success, response.text
    return response.json()


def test_contract_statement_same_snapshot_and_no_duplicate_monthly_actual(client):
    debt = test_api.make_account(client, "부채", "liability")
    cash = test_api.make_account(client, "통장", "asset")
    cost = test_api.make_account(client, "비용", "expense")
    monthly.transfer(client, cash, debt, 100, "2025-12-01")
    draw = monthly.transfer(client, cash, debt, 20)
    regular = monthly.transfer(client, debt, cash, 10)
    extra = monthly.transfer(client, debt, cash, 5)
    interest = monthly.transfer(client, cost, cash, 2)
    monthly.save(client, monthly.target("debt_principal", debt))
    actual = monthly.report(client)["rows"]["debt_principal"]["actual"]
    assert actual == "15"
    before = client.get("/api/transactions").json(), client.get("/api/balances").json()
    payload = command(debt)
    first = receipt = save(client, payload)
    for day, rate in [("2026-01-01", "3"), ("2026-01-15", "4")]:
        receipt = change(client, receipt, "rate", effective_date=day, annual_rate=rate)
    receipt = change(
        client,
        receipt,
        "statement",
        statement_date="2026-01-31",
        statement_balance="86",
        principal="15",
        interest="2",
        memo="확인",
    )
    for entry in [
        link(draw, debt, 20, "drawdown"),
        link(regular, debt, 10),
        link(extra, debt, 5, "extra_principal"),
        link(interest, cost, 2, "interest"),
    ]:
        receipt = change(
            client, receipt, "allocate", statement_date="2026-01-31", **entry
        )
    assert save(client, payload) == first
    save(client, dict(payload, version=1), 409)
    change(client, first, "rate", 409, effective_date="2026-01-16", annual_rate="1")
    save(client, command(debt, name="둘째", opening_principal="20", credit_limit=None))
    assert report(client, "2026-01-14")["loans"][0]["annual_rate"] == "3"
    assert report(client, "2026-01-15")["loans"][0]["annual_rate"] == "4"
    data = report(client)
    loan, second = data["loans"]
    assert (loan["closing_principal"], loan["interest"], loan["remaining_limit"]) == (
        "85",
        "2",
        "35",
    )
    assert loan["statements"][0]["difference"] == "-1"
    assert second["remaining_limit"] is None
    account = data["accounts"][0]
    assert (
        account["ledger_balance"],
        account["contract_total"],
        account["unallocated"],
    ) == ("105", "105", "0")
    assert monthly.report(client)["rows"]["debt_principal"]["actual"] == actual
    assert report(client) == data
    assert (
        client.get("/api/transactions").json(),
        client.get("/api/balances").json(),
    ) == before
    assert detail(client, regular["id"]) == regular


def test_overpayment_posting_capacity_and_backdated_checks_are_atomic(client):
    debt = test_api.make_account(client, "대출", "liability")
    cash = test_api.make_account(client, "통장", "asset")
    other = test_api.make_account(client, "별도", "liability")
    first, second = save(client, command(debt)), save(client, command(debt))
    paid = monthly.transfer(client, debt, cash, 100, "2026-01-03")
    future = monthly.transfer(client, cash, debt, 100, "2026-01-04")
    wrong = monthly.transfer(client, other, cash, 20)
    first = change(client, first, "allocate", **link(future, debt, 100, "drawdown"))
    for item in [
        link(paid, debt, 81),
        link(paid, debt, 1, "drawdown"),
        link(paid, debt, 1, "interest"),
        link(wrong, other, 1),
        link(paid, cash, 1),
        dict(link(paid, debt, 1), transaction_version="old"),
        dict(link(paid, debt, 1), transaction_id=wrong["id"]),
        link(paid, debt, 1, statement_date="2026-01-31"),
    ]:
        change(client, first, "allocate", 409, **item)
    first = change(client, first, "allocate", **link(paid, debt, 80))
    early = monthly.transfer(client, debt, cash, 5, "2026-01-02")
    change(client, first, "allocate", 409, **link(early, debt, 1, "extra_principal"))
    change(client, second, "allocate", 409, **link(paid, debt, 21))
    change(client, second, "allocate", **link(paid, debt, 20))
    change(
        client,
        first,
        "contract",
        409,
        account_id=debt,
        name="변경",
        opening_principal="79",
    )
    change(
        client,
        first,
        "contract",
        409,
        account_id=other,
        name="변경",
        opening_principal="80",
    )
    assert report(client)["loans"][0]["version"] == first["version"]


def test_archived_contract_retains_history_but_other_accounts_and_duplicate_dates_fail(
    client,
):
    debt = test_api.make_account(client, "대출", "liability")
    other = test_api.make_account(client, "기타", "liability")
    group = test_api.make_account(client, "그룹", "liability")
    test_api.make_child_account(client, "자녀", "liability", group)
    cash = test_api.make_account(client, "통장", "asset")
    paid = monthly.transfer(client, debt, cash, 5)
    receipt = save(client, command(debt))
    for account in [debt, other]:
        assert client.post(f"/api/accounts/{account}/archive").is_success
    with closing(connect(client.app.state.db_path)) as conn:
        usd = conn.execute(
            "INSERT INTO accounts(name,type,currency,position) VALUES('달러','liability','USD',10)"
        ).lastrowid
        conn.commit()
    for invalid in [debt, other, cash, group, usd, test_api.opening_account_id(client)]:
        save(client, command(invalid), 409)
        if invalid != debt:
            save(client, dict(command(invalid), **receipt), 409)
    receipt = save(client, dict(command(debt, name="수정"), **receipt))
    receipt = change(
        client,
        receipt,
        "rate",
        effective_date="2026-01-01",
        annual_rate="0.000000000000000001",
    )
    change(client, receipt, "rate", 409, effective_date="2026-01-01", annual_rate="3")
    for invalid in ["-1", "1e2", 3.1, "NaN", ""]:
        change(
            client,
            receipt,
            "rate",
            422,
            effective_date="2026-01-02",
            annual_rate=invalid,
        )
    change(client, receipt, "rate", 422, effective_date="2026-02-29", annual_rate="0")
    receipt = change(
        client,
        receipt,
        "rate",
        replace=True,
        effective_date="2026-01-01",
        annual_rate="0",
    )
    receipt = change(
        client, receipt, "statement", statement_date="2026-01-31", statement_balance=75
    )
    receipt = change(
        client,
        receipt,
        "statement",
        replace=True,
        statement_date="2026-01-31",
        statement_balance=76,
    )
    change(client, receipt, "allocate", **link(paid, debt, 5))
    loan = report(client)["loans"][0]
    assert loan["annual_rate"] == "0" and loan["statements"][0]["difference"] == "-1"


def test_edit_delete_relink_preserves_evidence_and_excludes_scenario(client):
    debt = test_api.make_account(client, "대출", "liability")
    cash = test_api.make_account(client, "통장", "asset")
    paid = monthly.transfer(client, debt, cash, 10)
    receipt = change(
        client, save(client, command(debt)), "allocate", **link(paid, debt, 10)
    )
    assert edit.put(client, paid, edit.body(paid, memo="정정")).is_success
    loan = report(client)["loans"][0]
    assert loan["closing_principal"] == "80"
    (entry,) = loan["allocations"]
    assert entry["needs_relink"] and entry["allocated_amount"] == "10"
    current = detail(client, paid["id"])
    receipt = change(
        client,
        receipt,
        "allocate",
        allocation_id=entry["id"],
        **link(current, debt, 10),
    )
    assert report(client)["loans"][0]["closing_principal"] == "70"
    assert client.delete(f"/api/transactions/{paid['id']}").is_success
    replacement = monthly.transfer(client, debt, cash, 10)
    loan = report(client)["loans"][0]
    assert loan["closing_principal"] == "80"
    (stale,) = loan["allocations"]
    assert stale["needs_relink"] and stale["live_posting_id"] is None
    assert entry["original_posting_id"] == stale["original_posting_id"]
    wrong = save(client, command(debt))
    change(
        client,
        wrong,
        "allocate",
        409,
        allocation_id=entry["id"],
        **link(replacement, debt, 5),
    )
    receipt = change(
        client,
        receipt,
        "allocate",
        allocation_id=entry["id"],
        **link(replacement, debt, 5),
    )
    receipt = change(
        client,
        receipt,
        "allocate",
        allocation_id=entry["id"],
        **link(replacement, debt, 9),
    )
    assert report(client)["loans"][0]["closing_principal"] == "71"
    scenario = client.post(
        "/api/scenarios", json=dict(name="계획", fork_date="2025-01-01")
    ).json()["scenario"]
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute(
            "UPDATE transactions SET scenario_id=? WHERE id=?",
            (scenario["id"], replacement["id"]),
        )
        conn.commit()
    assert report(client)["loans"][0]["allocations"][0]["needs_relink"]
    assert report(client)["postings"] == []
    change(client, receipt, "allocate", 409, **link(replacement, debt, 1))


def test_exact_derived_balances_exceed_storage_and_remain_readable(client):
    debt = test_api.make_account(client, "대출", "liability")
    cash = test_api.make_account(client, "은행", "asset")
    draw = monthly.transfer(client, cash, debt, 20)
    for invalid in [True, -1, 2.0, str(2**63), "1e2"]:
        save(client, command(debt, opening_principal=invalid), 422)
    save(client, command(debt, credit_limit="0"), 422)
    first = save(
        client, command(debt, opening_principal=str(2**63 - 1), credit_limit="1")
    )
    first = change(client, first, "allocate", **link(draw, debt, 20, "drawdown"))
    change(
        client, first, "statement", statement_date="2026-01-31", statement_balance="0"
    )
    save(client, command(debt, opening_principal="100"))
    data = report(client)
    loan = data["loans"][0]
    assert (
        loan["closing_principal"]
        == loan["statements"][0]["difference"]
        == "9223372036854775827"
    )
    assert loan["remaining_limit"] == "-9223372036854775826"
    assert data["accounts"][0]["unallocated"] == "-9223372036854775907"
    with closing(connect(client.app.state.db_path)) as conn:
        from moneymap.adapters.sqlite.loans import loan_report

        conn.execute("BEGIN")
        assert loan_report(conn, "2026-01-31")["loans"] == data["loans"]
        assert conn.in_transaction


def test_opening_system_entry_is_not_an_additional_drawdown(client):
    debt = test_api.make_account(client, "대출", "liability")
    opening = client.post(
        f"/api/accounts/{debt}/opening-balance",
        json=dict(date="2026-01-01", amount=80, state="negative"),
    )
    assert opening.status_code == 201, opening.text
    transaction = detail(client, opening.json()["id"])
    receipt = save(client, command(debt))
    data = report(client, transaction["date"])
    assert data["accounts"][0]["unallocated"] == "0"
    assert data["postings"] == []
    change(client, receipt, "allocate", 409, **link(transaction, debt, 80, "drawdown"))


@pytest.mark.parametrize("deleted", [False, True])
def test_last_drawdown_relink_checks_every_date_and_rolls_back(client, deleted):
    debt = test_api.make_account(client, "대출", "liability")
    cash = test_api.make_account(client, "은행", "asset")
    cost = test_api.make_account(client, "비용", "expense")
    receipt = save(client, command(debt, opening_principal="0"))
    draw = monthly.transfer(client, cash, debt, 20, "2026-01-01")
    paid = monthly.transfer(client, debt, cash, 20, "2026-01-03")
    receipt = change(client, receipt, "allocate", **link(draw, debt, 20, "drawdown"))
    receipt = change(client, receipt, "allocate", **link(paid, debt, 20))
    if deleted:
        assert client.delete(f"/api/transactions/{draw['id']}").is_success
        draw = monthly.transfer(client, cash, debt, 20, "2026-01-01")
    else:
        assert edit.put(client, draw, edit.body(draw, memo="정정")).is_success
        draw = detail(client, draw["id"])
    late = monthly.transfer(client, cash, debt, 20, "2026-01-05")
    interest = monthly.transfer(client, cost, cash, 20)
    before = report(client)
    entry = before["loans"][0]["allocations"][0]
    assert entry["needs_relink"]
    request = dict(**receipt, request_id=str(uuid4()))
    for invalid in [
        link(draw, debt, 10, "drawdown"),
        link(late, debt, 20, "drawdown"),
        link(interest, cost, 20, "interest"),
    ]:
        request["change"] = dict(
            action="allocate", allocation_id=entry["id"], **invalid
        )
        save(client, request, 409)
        assert report(client) == before
    request["change"] = dict(
        action="allocate", allocation_id=entry["id"], **link(draw, debt, 20, "drawdown")
    )
    assert save(client, request)["version"] == receipt["version"] + 1
    assert report(client, "2026-01-04")["loans"][0]["closing_principal"] == "0"


@pytest.mark.parametrize("first_amount", [10, 9])
def test_relink_multiple_stale_drawdowns_one_at_a_time(client, first_amount):
    debt = test_api.make_account(client, "대출", "liability")
    cash = test_api.make_account(client, "은행", "asset")
    receipt = save(client, command(debt, opening_principal="0"))
    draws = [monthly.transfer(client, cash, debt, 10) for _ in range(2)]
    for draw in draws:
        receipt = change(
            client, receipt, "allocate", **link(draw, debt, 10, "drawdown")
        )
    paid = monthly.transfer(client, debt, cash, 20, "2026-01-04")
    receipt = change(client, receipt, "allocate", **link(paid, debt, 20))
    for draw in draws:
        assert edit.put(client, draw, edit.body(draw, memo="정정")).is_success
    loan = report(client)["loans"][0]
    assert loan["closing_principal"] == "-20"
    first, second = loan["allocations"][:2]
    first_draw = detail(client, first["transaction_id"])
    second_draw = detail(client, second["transaction_id"])
    first_link = link(
        first_draw, debt, first_amount, "drawdown", allocation_id=first["id"]
    )
    last_link = link(second_draw, debt, 10, "drawdown", allocation_id=second["id"])
    receipt = change(client, receipt, "allocate", **first_link)
    if first_amount == 9:
        receipt = change(
            client,
            receipt,
            "statement",
            statement_date="2026-01-31",
            statement_balance="0",
        )
        larger = dict(first_link, allocated_amount="10")
        before = report(client)
        assert before["loans"][0]["closing_principal"] == "-11"
        for invalid in [
            last_link,
            dict(first_link, allocated_amount="8"),
            dict(last_link, allocation_id=first["id"]),
            dict(larger, statement_date="2026-01-31"),
        ]:
            change(client, receipt, "allocate", 409, **invalid)
            assert report(client) == before
        receipt = change(client, receipt, "allocate", **larger)
    partial = report(client)
    assert partial["loans"][0]["closing_principal"] == "-10"
    short = dict(last_link, allocated_amount="9")
    change(client, receipt, "allocate", 409, **short)
    assert report(client) == partial
    receipt = change(client, receipt, "allocate", **last_link)
    assert report(client)["loans"][0]["closing_principal"] == "0"
    change(client, receipt, "allocate", 409, **short)


def test_grouped_debt_remains_visible_until_transfer_and_explicit_relink(client):
    debt = test_api.make_account(client, "대출", "liability")
    cash = test_api.make_account(client, "은행", "asset")
    cost = test_api.make_account(client, "비용", "expense")
    monthly.transfer(client, cash, debt, 80, "2026-01-01")
    paid = monthly.transfer(client, debt, cash, 10)
    interest = monthly.transfer(client, cost, cash, 2)
    receipt = save(client, command(debt))
    receipt = change(client, receipt, "allocate", **link(paid, debt, 10))
    receipt = change(client, receipt, "allocate", **link(interest, cost, 2, "interest"))
    child = test_api.make_child_account(client, "세부 대출", "liability", debt)
    data = report(client)
    parent = next(row for row in data["accounts"] if row["id"] == debt)
    assert (
        parent["grouped"]
        and parent["contract_total"] == parent["ledger_balance"] == "70"
    )
    loan = data["loans"][0]
    assert loan["account_grouped"] and loan["closing_principal"] == "70"
    entry, fee = loan["allocations"]
    assert not entry["needs_relink"]
    change(client, receipt, "allocate", 409, **link(paid, debt, 1))
    assert client.post(
        f"/api/accounts/{debt}/reclassify-direct", params={"to": child}
    ).is_success
    data = report(client)
    assert any(row["id"] == debt and row["grouped"] for row in data["accounts"])
    loan = data["loans"][0]
    assert loan["account_grouped"] and loan["allocations"][0]["needs_relink"]
    assert not loan["allocations"][1]["needs_relink"]
    save(client, dict(command(debt), **receipt), 409)
    receipt = save(client, dict(command(child), **receipt))
    moved = report(client)["loans"][0]
    assert not moved["account_grouped"] and moved["account_id"] == child
    assert all(
        row["needs_relink"] and row["live_posting_id"] is None
        for row in moved["allocations"]
    )
    assert [row["original_posting_id"] for row in moved["allocations"]] == [
        entry["original_posting_id"],
        fee["original_posting_id"],
    ]
    change(
        client,
        receipt,
        "allocate",
        allocation_id=entry["id"],
        **link(detail(client, paid["id"]), child, 10),
    )
    data = report(client)
    assert data["loans"][0]["closing_principal"] == "70"
    account = next(row for row in data["accounts"] if row["id"] == child)
    assert account["contract_total"] == account["ledger_balance"] == "70"
    assert account["unallocated"] == "0"


def test_principal_and_rate_cutoffs():
    from moneymap.domain.loan import summarize

    rates = [
        dict(effective_date="2026-01-01", annual_rate="3"),
        dict(effective_date="2026-01-15", annual_rate="4"),
    ]
    entries = [
        dict(
            kind=kind,
            allocated_amount=amount,
            posting_date="2026-01-14",
            needs_relink=False,
        )
        for kind, amount in [
            ("drawdown", "20"),
            ("regular_principal", "10"),
            ("extra_principal", "5"),
            ("interest", "2"),
        ]
    ]
    statement = dict(statement_date="2026-01-15", statement_balance="86")
    result = summarize(80, 120, rates, entries, [statement], "2026-01-15")
    assert (
        result["closing_principal"],
        result["interest"],
        result["remaining_limit"],
    ) == ("85", "2", "35")
    assert result["statements"][0]["difference"] == "-1"
    assert result["annual_rate"] == "4"
    assert summarize(80, None, rates, entries, [], "2026-01-14")["annual_rate"] == "3"
    assert summarize(80, None, rates, entries, [], "2025-12-31")["annual_rate"] is None


def test_loan_migration_rollback_and_verified_restore(tmp_path):
    migrations = database.MIGRATIONS
    with closing(connect(str(tmp_path / "synthetic.db"))) as conn:
        with patch.object(database, "MIGRATIONS", migrations[:19]):
            init_db(conn)
        conn.execute(
            "INSERT INTO accounts(name,type,position) VALUES('합성','liability',1)"
        )
        conn.commit()

        def fail(db):
            migrations[19](db)
            raise RuntimeError("synthetic failure")

        with patch.object(database, "MIGRATIONS", (*migrations[:19], fail)):
            with pytest.raises(RuntimeError, match="synthetic failure"):
                init_db(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 19
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name LIKE 'loan%'"
        ).fetchone()
    (saved,) = (tmp_path / "backups").glob("migration-*.db")
    manifest = json.loads(saved.with_suffix(".db.sha256.json").read_text())
    assert hashlib.sha256(saved.read_bytes()).hexdigest() == manifest["sha256"]
    with (
        closing(connect(str(saved))) as source,
        closing(connect(str(tmp_path / "restore.db"))) as restored,
    ):
        source.backup(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 19
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        with patch.object(database, "MIGRATIONS", migrations[:20]):
            init_db(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 20
        assert restored.execute("SELECT id FROM accounts WHERE name='합성'").fetchone()
        assert restored.execute("SELECT * FROM loans").fetchall() == []
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []
