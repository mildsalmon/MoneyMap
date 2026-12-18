import pytest
from fastapi.testclient import TestClient

from moneymap.api import create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(str(tmp_path / "ledger.db"))) as api:
        yield api


URL = "/api/compound-preview"
PLAN = dict(
    start="0",
    annual="100",
    timing="begin",
    frequency="year",
    rebalance=True,
    assets=[dict(weight="50", rate="0"), dict(weight="50", rate="20")],
)


def compare(client, a, b, years=2):
    return client.post(URL, json={"years": years, "a": a, "b": b})


def test_timing_never_posts_or_creates_a_scenario(client):
    def snapshot():
        return [
            client.get("/api/" + path).json() for path in ("transactions", "scenarios")
        ]

    before = snapshot()
    for _ in range(2):
        response = compare(client, PLAN, dict(PLAN, timing="end"))
        assert response.status_code == 200, response.text
        assert response.json() == [
            dict(
                year=1,
                a=dict(principal="100", balance="110", gain="10"),
                b=dict(principal="100", balance="100", gain="0"),
            ),
            dict(
                year=2,
                a=dict(principal="200", balance="231", gain="31"),
                b=dict(principal="200", balance="210", gain="10"),
            ),
        ]
    assert snapshot() == before


def test_monthly_effective_rate_and_integer_contributions(client):
    monthly = dict(
        PLAN, frequency="month", annual="1200", assets=[dict(weight="100", rate="100")]
    )
    result = compare(client, monthly, dict(monthly, timing="end"), 1).json()[0]
    assert result["a"]["balance"] == "1782"
    assert result["b"]["balance"] == "1682"
    flat = dict(
        monthly,
        start="9007199254740993",
        annual="13",
        assets=[dict(weight="100", rate="0")],
    )
    result = compare(client, flat, dict(flat, timing="end")).json()[-1]
    assert result["a"] == result["b"]
    assert result["a"]["balance"] == "9007199254741019"


def test_rebalance_is_annual_and_original_weights_apply_to_new_money(client):
    result = compare(client, PLAN, dict(PLAN, rebalance=False)).json()[-1]
    assert result["a"]["balance"] == "231"
    assert result["b"]["balance"] == "232"
    loss = dict(
        PLAN, annual="101", assets=[dict(weight="100", rate="-100")], frequency="month"
    )
    result = compare(client, loss, dict(loss, timing="end")).json()[-1]
    assert result["a"]["balance"] == "0"
    assert result["b"]["balance"] == "9"


@pytest.mark.parametrize(
    "changes",
    [
        dict(assets=[dict(weight="99", rate="0")]),
        dict(assets=[dict(weight="100", rate="-100.01")]),
        dict(assets=[dict(weight="-1", rate="0"), dict(weight="101", rate="0")]),
        dict(assets=[]),
        dict(start=2.3),
        dict(annual="-2"),
        dict(rebalance="true"),
    ],
)
def test_invalid_assumption_rejects_the_pair(client, changes):
    assert compare(client, PLAN, dict(PLAN, **changes)).status_code == 422
