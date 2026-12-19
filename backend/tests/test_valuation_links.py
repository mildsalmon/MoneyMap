import pytest
import test_api
from test_api import make_account
from test_dividends import cash
from test_fills import fill, save as store
from test_net_worth import close
from test_valuations import read, save

client = test_api.client


def settings(client, account_id, overdraft):
    account = next(
        a for a in client.get("/api/accounts").json() if a["id"] == account_id
    )
    return client.put(
        f"/api/accounts/{account_id}/settings",
        json=dict(
            name=account["name"],
            version=account["version"],
            is_overdraft=overdraft,
            parent_id=None,
        ),
    )


def test_investment_marks_and_overdraft_settings_are_mutually_exclusive(client):
    fund = make_account(client, "투자", "asset")
    assert settings(client, fund, True).is_success
    save(client, fund, "40", status=400)
    assert settings(client, fund, False).is_success
    save(client, fund, "40", "2025-12")
    save(client, fund, "45")
    before = close(client)
    response = settings(client, fund, True)
    assert response.status_code == 409
    assert "평가" in response.text
    assert read(client, fund)["amount"] == "45"
    assert close(client) == before


def setup_sale(client, amount=15, currency="KRW"):
    fund = make_account(client, "투자", "asset")
    save(client, fund, "10", "2026-01")
    save(client, fund, "23", "2026-02")
    buy = store(
        client,
        fill(fund, 1, "5", "2", executed_at="2026-01-01T10:00", currency=currency),
    )
    link = cash(client, fund, amount)
    store(
        client,
        fill(
            fund,
            2,
            "1",
            "15",
            "sell",
            executed_at="2026-02-02T10:00",
            link=link,
            currency=currency,
        ),
    )
    return fund, buy, link


def test_sell_proceeds_exclude_recovered_principal_and_follow_cost_corrections(client):
    fund, buy, link = setup_sale(client)
    before = client.get("/api/transactions").json()
    result = read(client, fund, "2026-02")
    assert (result["realized"], result["performance"], result["valuation_gain"]) == (
        "13",
        "13",
        "0",
    )
    summary = close(client, "2026-01", "2026-02")
    assert (summary["net_income"], summary["valuation_change"], summary["other"]) == (
        "13",
        "0",
        "0",
    )
    store(client, fill(fund, 1, "5", "3", executed_at="2026-01-01T10:00", **buy))
    assert read(client, fund, "2026-02")["realized"] == "12"
    assert client.get("/api/transactions").json() == before


@pytest.mark.parametrize("change", ["amount", "currency", "version"])
def test_uncertain_sale_does_not_report_principal_as_profit(client, change):
    fund, _, link = setup_sale(
        client,
        amount=14 if change == "amount" else 15,
        currency="USD" if change == "currency" else "KRW",
    )
    if change == "version":
        from test_transaction_edit import detail, body, put

        row = detail(client, link["transaction_id"])
        assert put(client, row, body(row, description="재확인")).is_success
    result = read(client, fund, "2026-02")
    assert result["realized"] is None and result["valuation_gain"] is None
    assert result["performance"] == "13" and result["sources"][0]["fill_mismatch"]
    summary = close(client, "2026-01", "2026-02")
    assert (
        summary["unresolved"]
        and summary["valuation_change"] is None
        and summary["net_income"] is None
    )


def test_linked_purchase_capitalizes_fees_and_principal(client):
    fund = make_account(client, "투자", "asset")
    save(client, fund, "20", "2026-01")
    save(client, fund, "20", "2026-02")
    link = cash(client, fund, -11)
    store(client, fill(fund, 1, "5", "2", fee="1", link=link))
    report = read(client, fund, "2026-02")
    assert report["realized"] == report["valuation_gain"] == "0"
    summary = close(client, "2026-01", "2026-02")
    assert summary["net_income"] == summary["valuation_change"] == "0"


def test_replaced_posting_requires_relink_but_reused_transaction_does_not(client):
    from test_transaction_edit import detail, body, put

    fund, _, link = setup_sale(client)
    tid = link["transaction_id"]
    row = detail(client, tid)
    command = body(row)
    del command["postings"][0]["posting_id"]
    assert put(client, row, command).is_success
    assert client.get("/api/fx/fills").json()["rows"][0]["needs_relink"]
    assert read(client, fund, "2026-02")["realized"] is None
    assert close(client, "2026-01", "2026-02")["fill_mismatch"]
    assert client.delete(f"/api/transactions/{tid}").is_success
    from test_allocations import transfer

    income = row["postings"][1]["account_id"]
    assert transfer(client, fund, income, 25, "2026-02-02")["id"] == tid
    assert read(client, fund, "2026-02")["realized"] == "25"
    assert not close(client, "2026-01", "2026-02")["fill_mismatch"]


@pytest.mark.parametrize("kind", ["mark", "dividend", "fill"])
def test_investments_remain_accessible_after_attempted_grouping(client, kind):
    from test_dividends import entry

    fund = make_account(client, "투자", "asset")
    if kind == "mark":
        save(client, fund, "10")
    elif kind == "dividend":
        assert client.post("/api/fx/dividends", json=entry(fund)).is_success
    else:
        store(client, fill(fund, 1, "1", "100"))
    child = make_account(client, "새 계정", "asset")
    attempt = client.post(
        "/api/accounts", json=dict(name="하위 계정", type="asset", parent_id=fund)
    )
    assert attempt.status_code == 409
    assert test_api.update_settings(client, child, parent_id=fund).status_code == 409
    attempt = client.post(
        f"/api/accounts/{fund}/placeholder", json=dict(is_placeholder=True)
    )
    assert attempt.status_code == 409
    assert client.post("/api/accounts/seed-standard").is_success
    assert read(client, fund)["version"] == (1 if kind == "mark" else 0)


def test_without_marks_sale_is_not_all_profit(client):
    fund = make_account(client, "투자", "asset")
    store(client, fill(fund, 1, "5", "2"))
    link = cash(client, fund)
    store(client, fill(fund, 2, "1", "15", "sell", link=link))
    report = close(client, "2026-01", "2026-02")
    assert report["net_income"] == "13"
    assert report["change"] == "15"
    assert report["other"] == "2"


def test_without_marks_foreign_sale_principal_is_not_fx_gain(client):
    from contextlib import closing
    from moneymap.adapters.sqlite import connect
    from test_balance_history import insert
    from test_transaction_edit import detail

    fund = make_account(client, "투자", "asset")
    income = make_account(client, "수입", "income")
    with closing(connect(client.app.state.db_path)) as conn, conn:
        conn.execute(
            "UPDATE accounts SET currency='USD' WHERE id IN (?,?)", (fund, income)
        )
        tid = insert(conn, [fund, income], 1500, "2026-02-02", "USD")
    row = detail(client, tid)
    link = dict(
        transaction_id=tid,
        posting_id=row["postings"][0]["posting_id"],
        transaction_version=row["version"],
    )
    store(client, fill(fund, 1, "5", "2", currency="USD"))
    store(client, fill(fund, 2, "1", "15", "sell", link=link, currency="USD"))
    for day, rate in [("2026-02-02", "1000"), ("2026-02-28", "1100")]:
        quote = dict(rate_date=day, rate=rate, source="수동 환율", currency="USD")
        assert client.put("/api/fx/quotes", json=quote).is_success
    report = close(client, "2026-01", "2026-02")
    assert report["net_income"] == "13000"
    assert report["exchange_change"] == "1500"
    assert report["other"] == "2000"
    assert report["change"] == "16500"


def test_unconfirmed_income_defers_attribution_until_corrected(client):
    fund, _, _ = setup_sale(client)
    save(client, fund, "23", "2026-02", version=1, income_confirmed=False)
    save(client, fund, "25", "2026-03")
    for end in ["2026-02", "2026-03"]:
        report = close(client, "2026-01", end)
        assert report["change"] == ("13" if end == "2026-02" else "15")
        assert report["income_unconfirmed"] and report["income_sources"] == []
        assert all(
            report[k] is None
            for k in ("net_income", "valuation_change", "exchange_change", "other")
        )
    assert not close(client, "2026-02", "2026-03")["income_unconfirmed"]
    save(client, fund, "23", "2026-02", version=2)
    summary = close(client, "2026-01", "2026-03")
    assert not summary["income_unconfirmed"] and summary["net_income"] == "13"


def test_changing_sale_account_requires_relink_on_destination(client):
    from test_transaction_edit import detail, body, put

    _, _, link = setup_sale(client)
    destination = make_account(client, "정산 계정", "asset")
    save(client, destination, "15", "2026-02")
    row = detail(client, link["transaction_id"])
    command = body(row)
    command["postings"][0]["account_id"] = destination
    assert put(client, row, command).is_success
    assert read(client, destination, "2026-02")["realized"] is None
    assert close(client, "2026-01", "2026-02")["net_income"] is None
