from contextlib import closing
from datetime import date
from uuid import uuid4

import pytest
import test_api
from test_commitments import card_rule, confirm, report, save, schedule
from test_installments import purchase, setup, transaction
from test_live_projection import post
from test_scenario_lifecycle import account, create

from moneymap.adapters.sqlite import connect
from moneymap.adapters.sqlite.cash_month import cash_month_report
from moneymap.domain.cash_month import cash_month

client = test_api.client
AS_OF = date(2026, 2, 2)


def test_dates_and_scenario_validation(client):
    for month, day, sid, status in [
        ("2026-2", "2026-02-02", 1, 422),
        ("2026-02", "2026-02-29", 1, 422),
        ("0000-01", "2026-02-02", 1, 400),
        ("9999-12", "2026-02-02", 1, 400),
        ("2026-02", "2026-02-02", 99999, 404),
    ]:
        response = client.get(
            f"/api/scenarios/{sid}/cash-month", params=dict(month=month, as_of_date=day)
        )
        assert response.status_code == status, response.text


def test_exact_opening_exceeds_sqlite_integer(client):
    banks = []
    for index in range(2):
        bank = account(client, f"은행{index}", "asset")
        income = account(client, f"급여{index}", "income")
        banks.append(bank)
        with closing(connect(client.app.state.db_path)) as conn, conn:
            txn = conn.execute(
                "INSERT INTO transactions(scenario_id,date,description) VALUES(1,'2026-01-31','합성 이월')"
            ).lastrowid
            conn.executemany(
                "INSERT INTO postings(txn_id,account_id,amount) VALUES(?,?,?)",
                [(txn, income, -(2**62)), (txn, bank, 2**62)],
            )
            conn.execute("UPDATE transactions SET posted=1 WHERE id=?", (txn,))
    assert read(client, banks)["opening_balance"] == "9223372036854775808"


def test_only_selected_cash_flows_affect_balances_and_unassigned_are_visible(client):
    bank = account(client, "통장", "asset")
    other = account(client, "다른 통장", "asset")
    save(client, schedule(account_id=other, settlement_date="2026-02-03"))
    save(client, schedule(settlement_date="2026-02-03"))
    result = read(client, [bank])
    assert [row["amount"] for row in result["unassigned"]] == ["30"]
    assert result["baseline"]["closing_balance"] == "0"
    assert result["scenario"]["first_shortage_date"] is None


def test_frozen_installment_does_not_consume_scenario_bill_capacity(client):
    accounts = setup(client)
    bank = accounts["cash"]
    for title in ("미확정", "확정"):
        purchase(
            client,
            accounts,
            description=title,
            date="2026-01-01",
            months=2,
            principal=60,
            first_due_date="2026-02-10",
        )
    sid = create(client)["id"]
    rule = client.post(
        f"/api/scenarios/{sid}/rules",
        json=dict(
            scenario_version=1,
            description="대안 카드 청구",
            amount=30,
            from_account_id=bank,
            to_account_id=accounts["card"],
            schedule="monthly:10",
            start_date="2026-02-01",
        ),
    )
    assert rule.status_code == 201, rule.text
    group = next(
        item
        for item in report(client, month="2026-02")["candidates"]
        if item["options"][0]["title"] == "확정"
    )
    receipt = save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month="2026-02",
            token=group["token"],
            source_key=group["options"][0]["key"],
        ),
    )
    save(client, schedule(**receipt, account_id=bank, settlement_date="2026-02-15"))
    data = read(client, [bank], sid)
    assert data["baseline"]["closing_balance"] == "-60"
    assert data["scenario"]["closing_balance"] == "-60"


def test_reusable_read_only_snapshot_and_leap_month(client):
    bank = account(client, "통장", "asset")
    income = account(client, "급여", "income")
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute("PRAGMA query_only=ON")
        with pytest.raises(RuntimeError, match="snapshot"):
            cash_month_report(conn, 1, "2024-02", AS_OF, [bank])
        conn.execute("BEGIN")
        initial = cash_month_report(conn, 1, "2024-02", AS_OF, [bank])
        post(client, 1, "2024-02-29", [(bank, 1), (income, -1)])
        assert cash_month_report(conn, 1, "2024-02", AS_OF, [bank]) == initial
        assert len(initial["days"]) == 29 and conn.total_changes == 0
    assert read(client, [bank, bank], month="2024-02")["days"][-1]["balance"] == "1"


def test_today_counts_unpaid_installment_but_not_already_posted_rule(client):
    accounts = setup(client)
    bank = accounts["cash"]
    purchase(
        client,
        accounts,
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-02-02",
    )
    card_rule(
        client,
        {"cash": bank, "card": accounts["expense"]},
        7,
        start_date="2026-02-02",
        schedule="monthly:2",
    )
    assert read(client, [bank])["days"][1]["today_unsettled"] == "-37"
    assert client.post("/api/materialize").json()["created"] == 1
    day = read(client, [bank])["days"][1]
    assert day["actual_close"] == "-7"
    assert day["today_unsettled"] == "-30"
    assert day["balance"] == "-37"


def test_confirmed_aliases_move_only_the_selected_occurrence(client):
    accounts = setup(client)
    bank = accounts["cash"]
    card_rule(client, accounts)
    purchase(
        client,
        accounts,
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-01-10",
    )
    (group,) = report(client)["candidates"]
    assert {item["kind"] for item in group["options"]} == {
        "recurring_rule",
        "installment",
    }
    receipt = confirm(client, group)
    save(client, schedule(**receipt, account_id=bank, settlement_date="2026-01-15"))
    january = read(client, [bank], month="2026-01", as_of_date="2026-01-02")
    assert january["days"][9]["balance"] == "0"
    assert january["baseline"]["closing_balance"] == "-30"
    assert read(client, [bank])["baseline"]["closing_balance"] == "-30"


def test_confirmed_split_plan_preserves_other_leg_and_internal_transfer(client):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "저축", "asset")
    sid = create(client)["id"]
    post(
        client, sid, "2026-02-03", [(bank, -7), (other, -4), (accounts["expense"], 11)]
    )
    card_rule(
        client,
        {"cash": bank, "card": other},
        7,
        start_date="2026-02-05",
        schedule="monthly:5",
    )
    for group in report(client, month="2026-02")["candidates"]:
        option = group["options"][0]
        if option["account_id"] == bank:
            receipt = save(
                client,
                dict(
                    request_id=str(uuid4()),
                    version=0,
                    month="2026-02",
                    token=group["token"],
                    source_key=option["key"],
                ),
            )
            save(
                client,
                schedule(
                    **receipt, account_id=bank, amount="7", settlement_date="2026-02-07"
                ),
            )
    result = read(client, [bank, other], sid)
    assert result["days"][2]["balance"] == "-4"
    assert result["scenario"]["closing_balance"] == "-11"
    assert result["baseline"]["closing_balance"] == "-7"
    assert read(client, [other], sid)["baseline"]["closing_balance"] == "7"


def test_settlement_clock_and_exact_amounts(client):
    accounts = setup(client)
    bank = accounts["cash"]
    today = save(client, schedule(account_id=bank, settlement_date="2026-02-02"))
    tid = transaction(client, accounts["card"], bank, 20, date="2026-02-02")
    (posting,) = report(client, transaction_id=tid)["postings"]
    save(
        client,
        dict(
            **today,
            request_id=str(uuid4()),
            stage="settlement",
            transaction_id=tid,
            transaction_version=posting["transaction_version"],
            posting_id=posting["posting_id"],
            allocated_amount="20",
        ),
    )
    save(client, schedule(account_id=bank, settlement_date="2026-01-31"))
    save(client, schedule(account_id=bank))
    for _ in range(2):
        save(
            client,
            schedule(
                account_id=bank, amount=str(2**63 - 1), settlement_date="2026-02-03"
            ),
        )
    result = read(client, [bank])
    first, second, third = result["days"][:3]
    assert first["balance"] == "0"
    assert second["actual_close"] == "-20" and second["today_unsettled"] == "-10"
    assert second["balance"] == "-30"
    assert third["confirmed"] == "-18446744073709551614"
    assert result["baseline"]["closing_balance"] == "-18446744073709551644"
    assert [row["amount"] for row in result["overdue_unsettled"]] == ["30"]
    assert [row["amount"] for row in result["unscheduled_settlement"]] == ["30"]


def test_choose_live_won_asset_leaves_or_show_no_balances(client):
    bank = account(client, "은행", "asset")
    archived = account(client, "보관", "asset")
    assert client.post(f"/api/accounts/{archived}/archive").is_success
    group = client.post(
        "/api/accounts", json=dict(name="그룹", type="asset", is_placeholder=True)
    ).json()["id"]
    with closing(connect(client.app.state.db_path)) as conn:
        usd = conn.execute(
            "INSERT INTO accounts(name,type,currency,position) VALUES ('외화','asset','USD',10)"
        ).lastrowid
        conn.commit()
    empty = read(client, [])
    assert empty["accounts"] == [{"id": bank, "name": "은행"}]
    assert empty["days"] == [] and empty["opening_balance"] is None
    assert empty["baseline"] is empty["scenario"] is None
    for invalid in (
        usd,
        archived,
        group,
        999999,
        2**64,
        test_api.opening_account_id(client),
        *(account(client, kind, kind) for kind in ("expense", "liability", "income")),
    ):
        response = client.get(
            "/api/scenarios/1/cash-month",
            params=dict(
                month="2026-02", as_of_date="2026-02-02", account_ids=[bank, invalid]
            ),
        )
        assert response.status_code in (400, 422), response.text


def test_daily_closes_and_shortage():
    report = cash_month(
        date(2026, 2, 1),
        AS_OF,
        10,
        actual={2: -4},
        confirmed={},
        forecast={3: -8, 4: 5},
        assumptions={},
    )
    assert [day["balance"] for day in report["days"][1:4]] == ["6", "-2", "3"]
    assert len(report["days"]) == 28
    assert (
        report["baseline"]
        == report["scenario"]
        == {
            "closing_balance": "3",
            "first_shortage_date": "2026-02-03",
            "maximum_shortage": "2",
        }
    )


def read(client, ids, sid=1, **changes):
    params = dict(month="2026-02", as_of_date=AS_OF.isoformat(), account_ids=ids)
    response = client.get(f"/api/scenarios/{sid}/cash-month", params=params | changes)
    assert response.status_code == 200, response.text
    return response.json()


def test_actual_baseline_and_nested_assumptions_are_read_only(client):
    bank = account(client, "통장", "asset")
    savings = account(client, "저축", "asset")
    expense = account(client, "지출", "expense")
    income = account(client, "급여", "income")
    post(client, 1, "2026-01-31", [(income, -10), (bank, 10)])
    post(client, 1, "2026-02-01", [(bank, -7), (savings, 7)])
    post(client, 1, "2026-02-02", [(bank, -4), (expense, 4)])
    post(client, 1, "2026-02-03", [(bank, -99), (expense, 99)])
    for day, source, target, amount in [
        (3, bank, expense, 8),
        (4, income, bank, 5),
        (5, savings, bank, 7),
    ]:
        card_rule(
            client, {"cash": source, "card": target}, amount, schedule=f"monthly:{day}"
        )
    parent = create(client)["id"]
    post(client, parent, "2026-02-03", [(income, -2), (bank, 2)])
    child = client.post(
        "/api/scenarios",
        json=dict(name="대안", fork_date="2026-02-02", base_scenario_id=parent),
    ).json()["scenario"]["id"]
    post(client, child, "2026-02-06", [(bank, -6), (expense, 6)])
    before = [
        client.get(path).json()
        for path in (
            "/api/transactions",
            f"/api/scenarios/{child}/planned-transactions",
        )
    ]
    report = read(client, [bank, savings], child)
    assert report == read(client, [bank, savings], child)
    assert report["opening_balance"] == "10"
    assert [day["baseline_balance"] for day in report["days"][:5]] == [
        "10",
        "6",
        "-2",
        "3",
        "3",
    ]
    assert report["baseline"]["first_shortage_date"] == "2026-02-03"
    assert report["baseline"]["closing_balance"] == "3"
    assert report["scenario"]["first_shortage_date"] == "2026-02-06"
    assert report["scenario"]["maximum_shortage"] == "1"
    assert read(client, [bank], parent)["days"][0]["balance"] == "3"
    assert read(client, [savings])["scenario"]["first_shortage_date"] is None
    assert [
        client.get(path).json()
        for path in (
            "/api/transactions",
            f"/api/scenarios/{child}/planned-transactions",
        )
    ] == before
