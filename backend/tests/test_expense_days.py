import datetime as dt
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from test_balance_history import insert
from test_fx import buy, cmd

from moneymap.adapters.sqlite import connect
from moneymap.api import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "moneymap.routers.reporting.now", lambda: dt.datetime(2024, 3, 15)
    )
    with TestClient(create_app(str(tmp_path / "calendar.db"))) as client:
        yield client


def account(client, name, kind="expense", **extra):
    response = client.post("/api/accounts", json={"name": name, "type": kind, **extra})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def post(client, date, *entries):
    response = client.post(
        "/api/transactions",
        json={
            "date": date,
            "postings": [
                {"account_id": account_id, "amount": amount}
                for account_id, amount in entries
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def calendar(client, month="2024-02", **filters):
    response = client.get("/api/expense-days", params={"month": month, **filters})
    assert response.status_code == 200, response.text
    return response.json()


def test_split_counts_once_and_refunds_follow_posting_date(client):
    bank = account(client, "은행", "asset")
    cash = account(client, "현금", "asset")
    card = account(client, "카드", "liability")
    food, books = account(client, "식비"), account(client, "도서")
    post(client, "2024-02-01", (food, 6), (books, 4), (card, -10))
    post(client, "2024-02-02", (books, -3), (bank, 3))
    post(client, "2024-02-02", (bank, -8), (cash, 8))
    post(client, "2024-02-03", (card, 10), (bank, -10))
    post(client, "2024-02-29", (food, 5), (cash, -5))
    post(client, "2024-02-29", (food, -5), (cash, 5))
    post(client, "2024-03-01", (food, -6), (cash, 6))
    post(client, "2024-03-16", (food, 7), (cash, -7))

    def snapshot():
        transactions = client.get("/api/transactions")
        balances = client.get("/api/balances")
        assert transactions.is_success and balances.is_success
        return transactions.json(), balances.json()

    before = snapshot()
    result = calendar(client)
    assert result == calendar(client) == calendar(client, currency="KRW", scenario_id=1)
    assert result["net_amount"] == "7"
    days = result["days"]
    assert len(days) == 29
    assert [
        (day["date"], day["net_amount"], day["transaction_count"], day["has_entries"])
        for day in (days[0], days[1], days[2], days[-1])
    ] == [
        ("2024-02-01", "10", 1, True),
        ("2024-02-02", "-3", 1, True),
        ("2024-02-03", None, 0, False),
        ("2024-02-29", "0", 2, True),
    ]
    assert calendar(client, "2024-03")["net_amount"] == "-6"
    assert snapshot() == before


def test_calendar_and_history_share_account_union_but_keep_whole_transaction(client):
    bank = account(client, "은행", "asset")
    root = account(client, "생활", is_placeholder=True)
    food = account(client, "식비", parent_id=root)
    books = account(client, "도서", parent_id=root)
    other = account(client, "기타")
    split = post(client, "2024-02-01", (food, 6), (books, 4), (bank, -10))
    post(client, "2024-02-01", (other, 25), (bank, -25))
    post(client, "2024-02-02", (books, -3), (bank, 3))
    assert client.post(f"/api/accounts/{food}/archive").is_success
    selected = calendar(client, account_ids=food, include_descendants=False)
    assert selected["net_amount"] == "6"
    assert selected["days"][0]["partial_split"] is True
    assert not selected["days"][1]["has_entries"]
    for ids in [str(root), f"{food},{books}", f"{root},{food}"]:
        result = calendar(client, account_ids=ids)
        assert result["net_amount"] == "7"
        assert result["days"][0]["partial_split"] is False
        assert result["days"][0]["transaction_count"] == 1
        history = client.get(
            "/api/transaction-history",
            params={"start": "2024-02-01", "end": "2024-02-01", "account_ids": ids},
        ).json()
        assert history["total"] == 1
        assert history["items"][0]["id"] == split
        assert len(history["items"][0]["postings"]) == 3
    assert not calendar(client, account_ids=root, include_descendants=False)["days"][0][
        "has_entries"
    ]


def test_exact_daily_total_above_int64(client):
    pairs = [
        (account(client, f"비용{number}"), account(client, f"은행{number}", "asset"))
        for number in (1, 2)
    ]
    with closing(connect(client.app.state.db_path)) as conn, conn:
        for pair in pairs:
            insert(conn, pair, 2**62, "2024-02-03")
    result = calendar(client)
    assert (
        result["net_amount"] == result["days"][2]["net_amount"] == "9223372036854775808"
    )


def test_only_posted_actual_krw_excluding_fx_and_opening(client):
    bank, cost = account(client, "은행", "asset"), account(client, "경비")
    day = "2024-02-01"
    assert client.post(
        f"/api/accounts/{bank}/opening-balance",
        json={"date": day, "amount": 50000, "state": "positive"},
    ).is_success
    assert client.post(
        "/api/fx/trades", json=cmd(buy(bank, day=day, rate_date=day))
    ).is_success
    scenario = client.post(
        "/api/scenarios", json={"name": "가정", "fork_date": day}
    ).json()
    with closing(connect(client.app.state.db_path)) as conn, conn:
        insert(conn, (cost, bank), 8, day, scenario=scenario["scenario"]["id"])
        insert(conn, (cost, bank), 9, day, currency="USD")
        draft = insert(conn, (cost, bank), 10, day)
        conn.execute("UPDATE transactions SET posted=0 WHERE id=?", (draft,))
    assert not calendar(client)["days"][0]["has_entries"]
    txns = client.get("/api/transactions?exact_minor=true").json()
    assert len([txn for txn in txns if txn.get("fx_id")]) == 2


def test_invalid_month_or_account_does_not_broaden_query(client):
    bank, cost = account(client, "은행", "asset"), account(client, "식비")
    for month in ["0000-01", "2024-13", "2024-1", "2024-02-01", "2024-04"]:
        assert client.get(f"/api/expense-days?month={month}").status_code == 422
    for invalid in ["", "0", "1,", "a", "99999", "9" * 30, str(bank), f"{cost},{cost}"]:
        assert client.get(
            f"/api/expense-days?month=2024-02&account_ids={invalid}"
        ).status_code in (400, 422)
    for query in [
        "scenario_id=2",
        "currency=USD",
        "month=2024-01",
        "include_descendants=false",
        f"account_ids={cost}&account_ids={bank}",
    ]:
        assert client.get(f"/api/expense-days?month=2024-02&{query}").status_code == 422
    history = "/api/transaction-history?start=2024-02-01&end=2024-02-01"
    assert (
        client.get(f"{history}&account_id={bank}&account_ids={cost}").status_code == 422
    )
