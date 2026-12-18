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
