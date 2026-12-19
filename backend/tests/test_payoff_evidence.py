"""Cross-check a synthetic ledger through the same endpoints as the comparison UI."""

from uuid import uuid4

import pytest
import test_api
from test_allocations import transfer
from test_cash_month import add_plan, freeze
from test_commitments import card_rule, schedule
from test_commitments import save as save_commitment
from test_loans import change, command, link, save
from test_payoff import read, setup, snapshot
from test_scenario_lifecycle import account
from test_transaction_edit import body, detail, put

client = test_api.client
DUE = "2026-02-10"


def statement(client, loan, day=DUE, principal=30, interest=0):
    return change(
        client,
        loan,
        "statement",
        statement_date=day,
        statement_balance=str(100 - principal),
        principal=str(principal),
        interest=str(interest),
    )


@pytest.mark.parametrize("posting_date", ["2026-02-01", "2026-02-02"])
def test_fixed_prepaid_amount_independent_of_report_end(client, posting_date):
    url, p, debt, loan = setup(client)
    p.update(first_due=DUE, regular="30", extra="10", strategy="reduce")
    day = "2026-03-10"
    txn = transfer(client, debt, p["account_ids"][0], 10, posting_date)
    change(
        client,
        statement(client, loan, day),
        "allocate",
        statement_date=day,
        **link(txn, debt, 10),
    )
    before = snapshot(client)
    short = read(client, url, p)
    long = read(client, url, p, through="2026-05-10")
    assert short["periods"] == long["periods"][:1]
    assert short["days"] == long["days"][:28]
    period = short["periods"][0]
    if posting_date == p["as_of_date"]:
        assert (period["payoff_principal"], period["payoff_interest"]) == ("20", "8")
        assert short["days"][9]["payoff"] == "1"
        assert short["payoff"]["first_shortage_date"] is None
    else:
        assert short["opening_principal"] == "100"
        assert (period["payoff_principal"], period["payoff_interest"]) == ("22", "9")
    assert before == snapshot(client)


@pytest.mark.parametrize(
    ("old", "new", "end"),
    [
        ("actual", "scenario", DUE),
        ("actual", "actual", "2027-02-10"),
        ("actual", "actual", DUE),
        ("scenario", "scenario", DUE),
    ],
)
def test_rule_review_is_bound_to_owner_and_revision(client, old, new, end):
    url, p, debt, _ = setup(client)
    p["first_due"] = DUE
    root = url.removesuffix("/payoff-preview")
    sid = root.split("/")[-1]
    rule = dict(
        description="기존 회차",
        amount=30,
        schedule="monthly:10",
        start_date=DUE,
        end_date=DUE,
        from_account_id=p["account_ids"][0],
        to_account_id=debt,
    )

    def add(owner, version):
        if owner == "actual":
            return client.post("/api/rules", json=rule).json()["id"]
        return client.post(
            root + "/rules", json=dict(rule, scenario_version=version)
        ).json()["rule"]["id"]

    rid = add(old, 1)
    initial = read(client, url, p)
    key = initial["candidates"][0]["source_key"]
    if old == "actual":
        assert client.delete(f"/api/rules/{rid}").is_success
    else:
        assert client.delete(
            f"{root}/rules/{rid}", headers={"If-Match": f'"scenario-{sid}-v2"'}
        ).is_success
    rule["end_date"] = end
    assert rid == add(new, 1 if old == "actual" else 3)
    before = snapshot(client)
    assert "출처" in str(
        read(client, url, p, 400, review=initial["token"], replace=[key])
    )
    current = read(client, url, p)
    assert current["token"] != initial["token"]
    assert (
        read(client, url, p, review=current["token"])["baseline"]["closing_balance"]
        == "9"
    )
    assert before == snapshot(client)


@pytest.mark.parametrize("expenses", [(10,), (3,), (10, 3)])
def test_confirmed_split_requires_proof_before_replacing_expenses(client, expenses):
    url, p, debt, _ = setup(client)
    p.update(first_due=DUE, extra="0", regular="30")
    bank = p["account_ids"][0]
    legs = [(account(client, f"비용{n}", "expense"), n) for n in expenses]
    amount = 30 + sum(expenses)
    add_plan(client, int(url.split("/")[3]), (bank, -amount), (debt, 30), *legs)
    assert "분개" in str(read(client, url, p, 400))
    freeze(client, bank, "planned", amount)
    before = snapshot(client)
    assert "분개" in str(read(client, url, p, 400))
    assert snapshot(client) == before


def settle(client, receipt, txn, bank, amount):
    return save_commitment(
        client,
        dict(
            **receipt,
            request_id=str(uuid4()),
            stage="settlement",
            transaction_id=txn["id"],
            transaction_version=txn["version"],
            posting_id=next(
                row["posting_id"]
                for row in txn["postings"]
                if row["account_id"] == bank
            ),
            allocated_amount=str(amount),
        ),
    )


def test_generated_and_explicit_settlements_count_once(client):
    url, p, debt, loan = setup(client)
    bank = p["account_ids"][0]
    p.update(first_due=DUE, as_of_date=DUE, extra_date=DUE, regular="30")
    card_rule(client, dict(cash=bank, card=debt), start_date=DUE)
    receipt = freeze(client, bank, "recurring_rule")
    txn = detail(
        client, client.post("/api/materialize").json()["transactions"][0]["id"]
    )
    change(
        client,
        statement(client, loan),
        "allocate",
        statement_date=DUE,
        **link(txn, debt, 30),
    )
    result = read(client, url, p)
    assert (
        result["actual_close"],
        result["baseline"]["closing_balance"],
        result["baseline"]["remaining"],
    ) == ("19", "19", "70")
    assert result["periods"][0]["baseline_principal"] == "0"
    settle(client, receipt, txn, bank, 30)
    assert read(client, url, p) == result


def manual(client, bank):
    return save_commitment(
        client, schedule(account_id=bank, due_date=DUE, settlement_date=DUE)
    )


@pytest.mark.parametrize("principal", [0, 4])
def test_linked_interest_alone_or_with_principal_is_not_paid_twice(client, principal):
    url, p, debt, loan = setup(client)
    p.update(first_due=DUE, regular="20", extra="0")
    bank = p["account_ids"][0]
    expense = account(client, "비용", "expense")
    transfer(client, expense, bank, 14, p["as_of_date"])
    receipt = manual(client, bank)
    loan = statement(client, loan, principal=20, interest=10)
    legs = [
        dict(account_id=bank, amount=-3 - principal),
        dict(account_id=expense, amount=3),
    ]
    if principal:
        legs.append(dict(account_id=debt, amount=principal))
    txn = detail(
        client,
        client.post(
            "/api/transactions",
            json=dict(date=p["as_of_date"], description="선납", postings=legs),
        ).json()["id"],
    )
    settle(client, receipt, txn, bank, 3 + principal)
    loan = change(
        client,
        loan,
        "allocate",
        statement_date=DUE,
        **link(txn, expense, 3, "interest"),
    )
    if principal:
        read(client, url, p, 400)
        change(
            client, loan, "allocate", statement_date=DUE, **link(txn, debt, principal)
        )
    before = snapshot(client)
    review = read(client, url, p)
    (candidate,) = review["candidates"]
    assert candidate["required"] and candidate["amount"] == str(27 - principal)
    result = read(
        client, url, p, review=review["token"], replace=[candidate["source_key"]]
    )
    assert result["actual_close"] == str(32 - principal)
    assert result["baseline"]["closing_balance"] == "5"
    assert result["periods"][0]["baseline_interest"] == "7"
    assert result["periods"][0]["baseline_principal"] == str(20 - principal)
    assert snapshot(client) == before


@pytest.mark.parametrize(
    ("payment", "allocated", "target"), [(30, 30, 0), (8, 8, 0), (8, 5, 0), (8, 5, 3)]
)
def test_shared_debt_is_not_contract_identity(client, payment, allocated, target):
    url, p, debt, loan = setup(client)
    p["first_due"] = DUE
    bank = p["account_ids"][0]
    other = save(client, command(debt, name="별도", opening_principal="100"))
    receipt = manual(client, bank)
    txn = transfer(client, debt, bank, payment, p["as_of_date"])
    settle(client, receipt, txn, bank, payment)
    change(
        client,
        statement(client, other),
        "allocate",
        statement_date=DUE,
        **link(txn, debt, allocated),
    )
    if target:
        change(
            client,
            statement(client, loan),
            "allocate",
            statement_date=DUE,
            **link(txn, debt, target),
        )
    if payment != allocated:
        assert "연결" in str(read(client, url, p, 400, regular="30"))
    else:
        result = read(client, url, p)
        assert result["actual_close"] == str(49 - payment)
        assert result["baseline"]["closing_balance"] == "9"
        assert result["baseline"]["remaining"] == "100"


def test_changed_interest_settlement_cannot_hide_unpaid_balance(client):
    url, p, _, loan = setup(client)
    p.update(first_due=DUE, regular="20")
    bank = p["account_ids"][0]
    expense = account(client, "비용", "expense")
    receipt = manual(client, bank)
    txn = transfer(client, expense, bank, 3, p["as_of_date"])
    change(
        client,
        statement(client, loan, principal=20, interest=10),
        "allocate",
        statement_date=DUE,
        **link(txn, expense, 3, "interest"),
    )
    other = transfer(client, expense, bank, 3, p["as_of_date"])
    settle(client, receipt, other, bank, 3)
    assert "연결" in str(read(client, url, p, 400))
    assert put(client, other, body(other, memo="수정")).is_success
    assert "연결" in str(read(client, url, p, 400))


def test_confirmed_split_with_partial_payment_does_not_hide_unassigned_legs(client):
    url, p, debt, _ = setup(client)
    p.update(first_due=DUE, extra="0", regular="30")
    bank = p["account_ids"][0]
    food = account(client, "식비", "expense")
    add_plan(client, int(url.split("/")[3]), (bank, -33), (debt, 30), (food, 3))
    receipt = freeze(client, bank, "planned", 33)
    settle(client, receipt, transfer(client, food, bank, 3, p["as_of_date"]), bank, 3)
    assert "분개" in str(read(client, url, p, 400))


def test_only_one_manual_schedule_can_claim_a_statement_payment(client):
    url, p, debt, loan = setup(client)
    p.update(first_due=DUE, extra="0", regular="30")
    bank = p["account_ids"][0]
    food = account(client, "식비", "expense")
    first, second = manual(client, bank), manual(client, bank)
    txn = detail(
        client,
        client.post(
            "/api/transactions",
            json=dict(
                date=p["as_of_date"],
                description="복합",
                postings=[
                    dict(account_id=bank, amount=-10),
                    dict(account_id=debt, amount=5),
                    dict(account_id=food, amount=5),
                ],
            ),
        ).json()["id"],
    )
    for receipt in (first, second):
        settle(client, receipt, txn, bank, 5)
    change(
        client,
        statement(client, loan),
        "allocate",
        statement_date=DUE,
        **link(txn, debt, 5),
    )
    assert "연결" in str(read(client, url, p, 400))


def test_other_contract_partial_recurring_settlement_is_never_replaceable(client):
    url, p, debt, _ = setup(client)
    p["first_due"] = DUE
    bank = p["account_ids"][0]
    other = save(client, command(debt, name="별도", opening_principal="100"))
    card_rule(client, dict(cash=bank, card=debt), start_date=DUE)
    receipt = freeze(client, bank, "recurring_rule")
    txn = transfer(client, debt, bank, 8, p["as_of_date"])
    settle(client, receipt, txn, bank, 8)
    change(
        client,
        statement(client, other),
        "allocate",
        statement_date=DUE,
        **link(txn, debt, 8),
    )
    result = read(client, url, p)
    assert result["actual_close"] == "41"
    assert result["baseline"]["closing_balance"] == "9"


def test_proven_interest_does_not_claim_a_separate_partial_expense(client):
    url, p, _, loan = setup(client)
    p.update(first_due=DUE, regular="20", extra="0")
    bank = p["account_ids"][0]
    interest = account(client, "이자", "expense")
    food = account(client, "식비", "expense")
    receipt = manual(client, bank)
    txn = transfer(client, interest, bank, 3, p["as_of_date"])
    change(
        client,
        statement(client, loan, principal=20, interest=10),
        "allocate",
        statement_date=DUE,
        **link(txn, interest, 3, "interest"),
    )
    settle(client, receipt, txn, bank, 3)
    settle(
        client,
        manual(client, bank),
        transfer(client, food, bank, 3, p["as_of_date"]),
        bank,
        3,
    )
    review = read(client, url, p)
    (candidate,) = review["candidates"]
    assert candidate["source_key"] == f"commitment/{receipt['id']}"
    result = read(
        client, url, p, review=review["token"], replace=[candidate["source_key"]]
    )
    assert result["baseline"]["closing_balance"] == "-11"
