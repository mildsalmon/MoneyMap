import test_api
from test_allocations import transfer
from test_valuations import save

client = test_api.client


def close(client, start="2025-12", end="2026-01"):
    res = client.get("/api/net-worth", params=dict(start=start, end=end))
    assert res.is_success, res.text
    return res.json()


def setup_accounts(client):
    bank = test_api.make_account(client, "은행", "asset")
    investment = test_api.make_account(client, "증권", "asset")
    debt = test_api.make_account(client, "대출", "liability")
    income = test_api.make_account(client, "수입", "income")
    transfer(client, bank, debt, 50, "2025-12-01")
    transfer(client, bank, income, 100, "2025-12-02")
    transfer(client, investment, bank, 40, "2025-12-03")
    transfer(client, bank, income, 10)
    transfer(client, debt, bank, 20)
    return bank, investment, debt, income


def test_account_scoped_replacement_principal_and_latest_postings(client):
    bank, investment, debt, income = setup_accounts(client)
    save(client, investment, "40", "2025-12")
    save(client, investment, "45")
    before = client.get("/api/transactions").json()
    report = close(client)
    assert report == close(client)
    assert client.get("/api/transactions").json() == before
    assert report["opening"]["assets"] == "150"
    assert report["opening"]["liabilities"] == "50"
    end = report["closing"]
    assert (end["assets"], end["liabilities"], end["net_worth"]) == ("145", "30", "115")
    assert report["change"] == "15"
    assert report["net_income"] == "10"
    assert report["valuation_change"] == "5"
    assert report["other"] == "0"
    expense = test_api.make_account(client, "비용", "expense")
    payment = transfer(client, expense, bank, 7, "2026-01-31")
    assert close(client)["change"] == "8"
    assert close(client)["net_income"] == "3"
    assert client.delete(f"/api/transactions/{payment['id']}").is_success
    assert close(client) == report


def test_unmarked_month_and_separate_cash_require_complete_marks(client):
    _, fund, _, _ = setup_accounts(client)
    save(client, fund, "40", "2025-12")
    data = close(client)
    assert data["closing"]["missing"] == [fund]
    assert data["closing"]["net_worth"] is None
    assert data["closing"]["subtotal"] == "70"
    assert data["change"] is None and data["other"] is None
    save(client, fund, "40", include_cash=False)
    assert close(client)["closing"]["missing"] == [fund]
    save(client, fund, "40", include_cash=False, cash_amount="5", version=1)
    assert close(client)["closing"]["net_worth"] == "115"
    assert client.get("/api/net-worth?start=2026-01&end=2025-12").status_code == 400


def test_fx_principal_does_not_change_worth_without_gains(client):
    from test_fx import buy, cmd

    bank = test_api.make_account(client, "통장", "asset")
    assert client.post("/api/fx/trades", json=cmd(buy(bank))).is_success
    assert close(client, "2026-05", "2026-06")["closing"]["net_worth"] is None
    quote = dict(
        rate_date="2026-06-30", rate="1410", source="월말 환율", currency="USD"
    )
    assert client.put("/api/fx/quotes", json=quote).is_success
    data = close(client, "2026-05", "2026-06")
    assert data["closing"]["net_worth"] == "3"
    assert data["change"] == "3"
    assert data["net_income"] == "-100"
    assert data["exchange_change"] == "103"
    assert data["valuation_change"] == "0"
    assert data["other"] == "0"
    assert data["changes"][0]["kind"] == "exchange"
    assert data["income_sources"][0]["amount"] == "-100"


def test_missing_opening_mark_and_overdraft(client):
    bank = test_api.make_account(client, "마이너스", "asset")
    fund = test_api.make_account(client, "연금", "asset")
    other = test_api.make_account(client, "은행", "asset")
    current = next(a for a in client.get("/api/accounts").json() if a["id"] == bank)
    assert client.put(
        f"/api/accounts/{bank}/settings",
        json=dict(
            name=current["name"],
            version=current["version"],
            is_overdraft=True,
            parent_id=None,
        ),
    ).is_success
    transfer(client, fund, bank, 30)
    transfer(client, other, fund, 5)
    save(client, fund, "30")
    data = close(client)
    assert data["opening"]["missing"] == [fund]
    assert data["closing"]["liabilities"] == "30"
    assert data["closing"]["assets"] == "35"
    save(client, fund, "0", "2025-12")
    data = close(client)
    assert data["change"] == "5"
    assert data["changes"] == [
        dict(account_id=fund, name="연금", kind="valuation", amount="5")
    ]


def test_opening_equity_and_archived_balance_in_other_change(client):
    bank = test_api.make_account(client, "종료 계정", "asset")
    res = client.post(
        f"/api/accounts/{bank}/opening-balance",
        json={"date": "2026-01-04", "amount": 5, "state": "positive"},
    )
    assert res.is_success, res.text
    assert client.post(f"/api/accounts/{bank}/archive").is_success
    result = close(client)
    assert result["other"] == "5"
    assert result["closing"]["accounts"][0]["archived"]
    assert result["equity_sources"][0]["amount"] == "5"


def test_legacy_currency_mismatch_is_not_a_complete_total(tmp_path):
    from datetime import date
    from test_dashboard_krw import seed_v8
    from fastapi.testclient import TestClient
    from moneymap.api import create_app

    path = tmp_path / "mixed.db"
    bank = seed_v8(path, date(2026, 1, 2), True)
    with TestClient(create_app(str(path))) as client:
        result = close(client)
        assert result["net_income"] is None
        assert bank in result["closing"]["missing"]
        assert result["closing"]["net_worth"] is None
        assert result["unresolved"]
