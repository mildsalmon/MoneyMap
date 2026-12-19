from uuid import uuid4
import test_api
from test_api import make_account
from test_dividends import cash, entry

client = test_api.client

path = "/api/fx/fills"


def fill(bank, sequence, quantity, price, side="buy", fee="0", **changes):
    return {
        **dict(
            request_id=str(uuid4()),
            version=0,
            account_id=bank,
            symbol="ABC",
            currency="KRW",
            executed_at="2026-02-01T10:00",
            sequence=sequence,
            side=side,
            quantity=quantity,
            price=price,
            fee=fee,
        ),
        **changes,
    }


def save(client, payload, status=200):
    res = client.post(path, json=payload)
    assert res.status_code == status, res.text
    return res.json()


def test_average_cost_and_correction_rollback(client):
    bank = make_account(client, "투자", "asset")
    before = client.get("/api/transactions").json()
    first = fill(bank, 1, "2", "9", fee="2")
    saved = save(client, first)
    assert save(client, first) == saved
    save(client, fill(bank, 2, "1", "10"))
    save(client, fill(bank, 3, "1", "14", "sell", "1"))
    report = client.get(path).json()
    row = report["rows"][0]
    assert (row["average"], row["realized"], row["remaining"], row["cost"]) == (
        "10",
        "3",
        "2",
        "20",
    )
    save(client, fill(bank, 4, "3", "1", "sell"), 400)
    save(client, fill(bank, 1, "2", "9", "sell", **saved), 400)
    assert client.get(path).json() == report
    save(client, fill(bank, 1, "2", "7", fee="1", **saved))
    assert client.get(path).json()["rows"][0]["cost"] == "16.666666666666666667"
    assert client.get("/api/transactions").json() == before


def test_exact_decimal_limits_sequence_and_time(client):
    bank = make_account(client, "투자", "asset")
    save(client, fill(bank, 2, "0.1", "2"))
    save(client, fill(bank, 1, "0.2", "2", executed_at="2026-02-01T10:00:00"))
    assert client.get(path).json()["rows"][0]["remaining"] == "0.3"
    save(client, fill(bank, 1, "1", "1"), 409)
    save(client, fill(bank, 3, "0.0000000000000000001", "1"), 422)
    save(client, fill(bank, 3, "1", "0.1234567890123456789"), 422)
    save(client, fill(bank, 3, "0.3", "1", "sell", symbol="B"), 400)
    save(client, fill(bank, 3, "0.3", "1", "sell"))
    last = client.get(path).json()["rows"][0]
    assert (
        last["average"] is None and last["cost"] == "0" and last["realized"] == "-0.3"
    )


def test_cash_link_uses_a_single_live_leg_and_checks_direction(client):
    bank = make_account(client, "투자", "asset")
    link = cash(client, bank, 15)
    save(client, fill(bank, 1, "5", "2", link=link), 400)
    save(client, fill(bank, 1, "5", "2"))
    save(client, fill(bank, 2, "1", "15", "sell", link=link))
    assert (
        client.post("/api/fx/dividends", json=entry(bank, link=link)).status_code == 409
    )
    assert client.delete("/api/transactions/" + str(link["transaction_id"])).is_success
    last = client.get(path).json()["rows"][0]
    assert last["needs_relink"] and last["remaining"] == "4"


def test_won_cash_reference_does_not_change_foreign_cost(client):
    bank = make_account(client, "투자", "asset")
    link = cash(client, bank, -27000)
    save(client, fill(bank, 1, "2", "9", currency="USD", fee="200", link=link))
    (row,) = client.get(path).json()["rows"]
    assert row["actual"] == "-27000" and row["actual_currency"] == "KRW"
    assert row["currency"] == "USD" and row["cost"] == "20"
