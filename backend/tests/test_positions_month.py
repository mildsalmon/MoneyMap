from test_api import client, make_account
from test_fills import fill, save
from moneymap.adapters.sqlite import connect
from contextlib import closing

path = "/api/fx/positions-month"


def close(symbol, price, currency="JPY", day="2026-02-28", previous=False):
    return dict(
        symbol=symbol, currency=currency, day=day, price=price, previous=previous
    )


def preview(client, bank, quotes, cash="5", status=200):
    res = client.post(
        path, json=dict(account_id=bank, month="2026-02", quotes=quotes, cash=cash)
    )
    assert res.status_code == status, res.text
    return res.json()


def test_month_end_price_weights_and_account_scope(client):
    bank = make_account(client, "투자", "asset")
    save(client, fill(bank, 1, "2", "5", currency="JPY"))
    save(client, fill(bank, 1, "1", "14", symbol="B"))
    save(
        client,
        fill(bank, 2, "20", "10", currency="JPY", executed_at="2026-03-01T00:00"),
    )
    # In a standalone development branch #44 may be absent. Run the
    # integration checks through its public API whenever it is installed.
    integrated = "/api/valuations" in client.app.openapi()["paths"]
    mark = dict(
        account_id=bank, month="2026-02", amount="45", version=0, include_cash=True
    )
    if integrated:
        assert client.post("/api/valuations", json=mark).is_success
    quotes = [close("ABC", "6"), close("B", "16", "KRW")]
    missing = preview(client, bank, quotes)
    assert missing["total"] is None and all(
        r["weight"] is None for r in missing["rows"]
    )
    assert client.put(
        "/api/fx/quotes",
        json=dict(currency="JPY", rate_date="2026-02-28", rate="2", source="fixture"),
    ).is_success
    with closing(connect(client.app.state.db_path)) as conn:
        before = list(conn.iterdump())
        result = preview(client, bank, quotes)
        assert result["total"] == "40"
        assert result["difference"] == ("0" if integrated else None)
        first = result["rows"][0]
        assert (first["won"], first["gain_won"], first["weight"]) == ("24", "4", "60")
        assert preview(client, bank, quotes) == result
        assert list(conn.iterdump()) == before
    if integrated:
        assert preview(client, bank, quotes, cash=None)["difference"] is None
        assert client.post(
            "/api/valuations", json=dict(mark, version=1, include_cash=False)
        ).is_success
        assert preview(client, bank, quotes)["difference"] == "-5"


def test_account_mark_includes_cash_only_once():
    from fractions import Fraction
    from moneymap.domain.fills import Holding
    from moneymap.domain.positions_month import MonthPreview, compare

    report = MonthPreview(
        account_id=7, month="2026-02", quotes=[close("ABC", "40", "KRW")], cash="5"
    )
    holding = {(7, "ABC", "KRW"): Holding(quantity=Fraction(1), cost=Fraction(38))}
    assert (
        compare(holding, report, {}, {"amount": 45, "include_cash": True})["difference"]
        == "0"
    )
    assert (
        compare(holding, report, {}, {"amount": 45, "include_cash": False})[
            "difference"
        ]
        == "-5"
    )


def test_no_holiday_fallback_or_division_by_zero(client):
    bank = make_account(client, "투자", "asset")
    save(client, fill(bank, 1, "2", "5"))
    old = close("ABC", "6", "KRW", "2026-02-27")
    preview(client, bank, [old], status=422)
    preview(client, bank, [dict(old, previous=True, day="2026-03-01")], status=422)
    holiday = preview(client, bank, [dict(old, previous=True)])
    assert holiday["total"] == "12" and holiday["difference"] is None
    assert preview(client, bank, [])["total"] is None
    zero = close("ABC", "0", "KRW")
    preview(client, bank, [zero, zero], status=422)
    (row,) = preview(client, bank, [zero])["rows"]
    assert row["weight"] is None and row["won"] == "0" and row["gain_won"] == "-10"


def test_today_fx_rate_is_required_even_with_previous_close(client):
    bank = make_account(client, "투자", "asset")
    save(client, fill(bank, 1, "2", "5", currency="JPY"))
    assert client.put(
        "/api/fx/quotes",
        json=dict(currency="JPY", rate_date="2026-02-27", rate="2", source="fixture"),
    ).is_success
    prior = close("ABC", "6", "JPY", "2026-02-27", True)
    (row,) = preview(client, bank, [prior])["rows"]
    assert row["gain"] == "2" and row["won"] is None and row["weight"] is None
