import unicodedata
from contextlib import closing
from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from fixtures.account_history_ledger import migrate_in_may, seed_v11
from moneymap.adapters.sqlite import connect
from moneymap.adapters.sqlite.entry_hints import entry_hints
from moneymap.api import create_app
from moneymap.domain import Account, AccountType
from moneymap.domain.entry_hints import ExpenseHint, recent_hints

URL = "/api/transaction-input/entry-hints"


@pytest.fixture
def client(tmp_path):
    path = tmp_path / "hints.db"
    seed_v11(path)
    migrate_in_may(path)
    with TestClient(create_app(str(path))) as app:
        yield app


def create(client, resource, **body):
    result = client.post(f"/api/{resource}", json=body)
    assert result.status_code == 201, result.text
    return result.json()["id"]


def purchase(client, day, payment, *expenses, item="점심"):
    return create(
        client,
        "transactions",
        date=day,
        description=item,
        memo="개인 메모",
        postings=[
            {"account_id": payment, "amount": -500 * len(expenses)},
            *[
                {"account_id": account, "amount": 500, "category_id": category}
                for account, category in expenses
            ],
        ],
    )


def hints(client, day="2020-06-01", memo="점심"):
    response = client.get(URL, params={"memo": memo, "date": day})
    assert response.status_code == 200, response.text
    return response.json()


def test_latest_split_categories_and_payment_are_independent_read_only(client):
    dining = create(client, "living-categories", name="외식")
    delivery = create(client, "living-categories", name="배달")
    purchase(client, "2020-05-31", 6, (3, dining), (3, delivery))
    purchase(client, "2020-05-20", 2, (3, delivery))
    purchase(client, "2020-05-30", 2, (3, None), item="점심 식사")
    purchase(client, "2020-06-02", 2, (3, None))

    def snapshot():
        return (
            client.get("/api/transactions").json(),
            client.get("/api/statistics?start=2020-05-01&end=2020-06-30").json()[
                "balances"
            ],
        )

    before = snapshot()
    expected = {
        "payments": [6, 2],
        "expenses": [
            {"account_id": 3, "category_id": dining},
            {"account_id": 3, "category_id": delivery},
        ],
    }
    assert hints(client, memo=unicodedata.normalize("NFD", " 점심 ")) == expected
    assert hints(client) == expected
    assert hints(client, memo="개인 메모") == {"payments": [], "expenses": []}
    assert snapshot() == before


def test_candidates_use_day_close_for_creation_group_archive_and_restore(client):
    purchase(client, "2020-05-17", 2, (3, None))
    child = create(client, "accounts", name="새 통장", type="asset", parent_id=2)
    event = client.get(f"/api/accounts/{child}/state-history").json()["events"][0]
    assert client.post(
        f"/api/accounts/{child}/state-history/{event['seq']}/corrections",
        json={"effective_date": "2020-06-02", "expected_revision": event["revision"]},
    ).is_success
    purchase(client, "2020-05-01", child, (3, None))
    assert client.post(
        f"/api/accounts/{child}/archive?effective_date=2020-06-03"
    ).is_success
    assert client.post(
        f"/api/accounts/{child}/restore?effective_date=2020-06-04"
    ).is_success
    assert client.post("/api/accounts/3/archive?effective_date=2020-06-04").is_success
    assert hints(client)["payments"] == [2]
    assert hints(client, "2020-06-02")["payments"] == [child]
    assert hints(client, "2020-06-03") == {
        "payments": [],
        "expenses": [{"account_id": 3, "category_id": None}],
    }
    assert hints(client, "2020-06-04") == {"payments": [child], "expenses": []}


def test_five_unique_candidates_per_role_after_filtering():
    accounts = [
        Account(id=1, name="식비", type=AccountType.EXPENSE),
        Account(id=2, name="시스템", type=AccountType.ASSET, is_system=True),
        Account(id=3, name="그룹", type=AccountType.ASSET, is_placeholder=True),
        Account(id=4, name="수익", type=AccountType.INCOME),
        Account(id=5, name="달러", type=AccountType.ASSET, currency="USD"),
        *[
            Account(id=number, name=str(number), type=AccountType.LIABILITY)
            for number in range(6, 13)
        ],
    ]
    rows = [(number, None) for number in (2, 3, 4, 5, 6, 6, 7, 8, 9, 10, 11, 12)]
    rows.extend((1, category) for category in (9, 9, 8, 7, 6, 5, 4))
    result = recent_hints(accounts, rows)
    assert result.payments == [6, 7, 8, 9, 10]
    assert result.expenses == [ExpenseHint(1, number) for number in (9, 8, 7, 6, 5)]


def test_excludes_opening_exchange_rules_blank_and_nonactual_postings(client):
    create(
        client,
        "accounts/2/opening-balance",
        amount=500,
        state="positive",
        date="2020-05-19",
    )
    create(
        client,
        "fx/trades",
        request_id=str(uuid4()),
        trade=dict(
            currency="USD",
            side="buy",
            day="2020-06-01",
            quantity="10.25",
            cash="14450",
            fee="100",
            rate="1400",
            rate_date="2020-06-01",
            source="합성 명세서",
            bank_id=2,
        ),
    )
    purchase(client, "2020-05-21", 2, (3, None), item="")
    generated = purchase(client, "2020-05-22", 2, (3, None))
    with closing(connect(client.app.state.db_path)) as conn, conn:
        conn.execute(
            "UPDATE transactions SET entry_origin='rule' WHERE id=?", (generated,)
        )
        conn.execute(
            "INSERT INTO scenarios(id,name,base_scenario_id,fork_date) VALUES(2,'가상',1,'2020-05-01')"
        )
        for scenario in (1, 2):
            txn = conn.execute(
                "INSERT INTO transactions(scenario_id,date,description,item_key,entry_origin) "
                "VALUES(?,'2020-05-21','점심','점심','user')",
                (scenario,),
            ).lastrowid
            conn.execute(
                "INSERT INTO postings(txn_id,account_id,amount) VALUES(?,2,-50),(?,3,50)",
                (txn, txn),
            )
            if scenario == 2:
                conn.execute("UPDATE transactions SET posted=1 WHERE id=?", (txn,))
    for item in ("점심", "  ", "개시잔액: 이력 통장", "USD 환전 매수"):
        assert hints(client, memo=item) == {"payments": [], "expenses": []}


@pytest.mark.parametrize("day", ["2020-02-31", "0", "2020-02-01T00:00:00"])
def test_only_accepts_calendar_dates(client, day):
    assert client.get(URL, params={"date": day, "memo": "점심"}).status_code == 422


def test_read_only_lookup_uses_item_index_instead_of_scanning_unrelated_days(client):
    purchase(client, "2020-05-21", 2, (3, None))
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute("PRAGMA query_only=ON")
        statements = []
        conn.set_trace_callback(statements.append)
        result = entry_hints(conn, "점심", date(2020, 6, 1))
        assert result.payments == [2]
        assert conn.total_changes == 0
        conn.set_trace_callback(None)
        plan = [
            row[3]
            for statement in statements
            if "FROM transactions" in statement
            for row in conn.execute("EXPLAIN QUERY PLAN " + statement)
        ]
        assert any("idx_txn_input_item" in step for step in plan), plan


def test_refunds_and_transfers_are_not_purchase_hints(client):
    purchase(client, "2020-05-01", 2, (3, None))
    category = create(client, "living-categories", name="환불")
    for other in (3, 2):
        create(
            client,
            "transactions",
            date="2020-05-02",
            description="점심",
            postings=[
                {"account_id": 6, "amount": 100},
                {
                    "account_id": other,
                    "amount": -100,
                    **({"category_id": category} if other == 3 else {}),
                },
            ],
        )
    assert hints(client) == {
        "payments": [2],
        "expenses": [{"account_id": 3, "category_id": None}],
    }
    create(
        client,
        "transactions",
        date="2020-05-03",
        description="혼합",
        postings=[
            {"account_id": 2, "amount": -200},
            {"account_id": 6, "amount": 100},
            {"account_id": 3, "amount": 150},
            {"account_id": 3, "amount": -50, "category_id": category},
        ],
    )
    assert hints(client, memo="혼합") == hints(client)
