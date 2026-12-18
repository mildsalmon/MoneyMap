"""A comparison may replace an expense only while the original evidence still agrees."""

import pytest
import test_api
from test_allocations import transfer
from test_cash_month import add_plan, branch, freeze
from test_cash_month import read as cash_month
from test_commitments import card_rule, save, schedule
from test_commitments import report as commitments
from test_loans import change, link, report
from test_payoff import read, setup, snapshot
from test_payoff_evidence import DUE, manual, settle, statement
from test_scenario_lifecycle import account
from test_transaction_edit import body, detail, put

client = test_api.client
START = "2026-02-01"
NEXT = "2026-02-02"


@pytest.mark.parametrize("interest,food,principal", [(3, 3, 0), (2, 7, 0), (3, 7, 4)])
def test_single_withdrawal_cannot_prove_a_partial_expense_is_a_loan(
    client, interest, food, principal
):
    url, p, debt, loan = setup(client)
    p.update(first_due=DUE, regular="20", extra="0")
    bank = p["account_ids"][0]
    cost = account(client, "이자", "expense")
    meal = account(client, "식비", "expense")
    legs = [(bank, -interest - food - principal), (cost, interest), (meal, food)]
    if principal:
        legs.append((debt, principal))
    txn = detail(
        client,
        client.post(
            "/api/transactions",
            json=dict(
                date=START,
                description="묶음",
                postings=[dict(account_id=a, amount=n) for a, n in legs],
            ),
        ).json()["id"],
    )
    loan = change(
        client,
        statement(client, loan, principal=20, interest=10),
        "allocate",
        statement_date=DUE,
        **link(txn, cost, interest, "interest"),
    )
    if principal:
        change(
            client, loan, "allocate", statement_date=DUE, **link(txn, debt, principal)
        )
    settle(client, manual(client, bank), txn, bank, interest + principal)
    before = snapshot(client)
    error = read(client, url, p, 400)
    assert "분개" in str(error) and "연결" in str(error)
    assert snapshot(client) == before


def compare_review(client, url, p, review):
    if "candidates" not in review:
        return review
    (candidate,) = review["candidates"]
    return read(
        client, url, p, review=review["token"], replace=[candidate["source_key"]]
    )


@pytest.mark.parametrize(
    "old,new", [(NEXT, START), (START, NEXT), ("2026-02-03", NEXT)]
)
@pytest.mark.parametrize("first", ["statement_only", "statement", "settlement"])
def test_date_move_needs_current_loan_and_settlement_links(client, old, new, first):
    url, p, debt, loan = setup(client)
    p.update(first_due=DUE, regular="30", extra="0")
    bank = p["account_ids"][0]
    transfer(client, account(client, "기타", "expense"), bank, 4, START)
    txn = transfer(client, debt, bank, 10, old)
    loan = change(
        client,
        statement(client, loan, interest=10),
        "allocate",
        statement_date=DUE,
        **link(txn, debt, 10),
    )
    scheduled = first != "statement_only"
    if scheduled:
        receipt = settle(
            client,
            save(
                client,
                schedule(
                    account_id=bank, amount="40", due_date=DUE, settlement_date=DUE
                ),
            ),
            txn,
            bank,
            10,
        )
    prior = read(client, url, p)
    assert compare_review(client, url, p, prior)["baseline"]["closing_balance"] == "5"
    assert put(client, txn, body(txn, date=new)).is_success
    current = detail(client, txn["id"])
    entry = report(client, START)["loans"][0]["allocations"][0]
    assert entry["needs_relink"]
    before = snapshot(client)
    if min(old, new) > START:
        result = compare_review(client, url, p, read(client, url, p))
        assert (
            result["actual_close"],
            result["opening_principal"],
            result["baseline"]["closing_balance"],
        ) == ("45", "100", "5")
        assert before == snapshot(client)
        return
    if scheduled:
        read(
            client,
            url,
            p,
            400,
            review=prior["token"],
            replace=[prior["candidates"][0]["source_key"]],
        )
    assert "연결" in str(read(client, url, p, 400))
    assert before == snapshot(client)

    def restore_statement():
        change(
            client,
            loan,
            "allocate",
            statement_date=DUE,
            allocation_id=entry["id"],
            **link(current, debt, 10),
        )

    def restore_settlement():
        payment = commitments(client, month="2026-02", as_of=START)["rows"][0][
            "allocations"
        ][0]
        assert payment["needs_relink"]
        settle(client, dict(receipt, replace_id=payment["id"]), current, bank, 10)

    if scheduled:
        restore, remaining = (
            (restore_statement, restore_settlement)
            if first == "statement"
            else (restore_settlement, restore_statement)
        )
        restore()
        assert "연결" in str(read(client, url, p, 400))
        remaining()
    else:
        restore_statement()
    result = compare_review(client, url, p, read(client, url, p))
    assert (result["actual_close"], result["opening_principal"]) == (
        ("35", "90") if new == START else ("45", "100")
    )
    assert result["baseline"]["closing_balance"] == "5"
    assert result["baseline"]["first_shortage_date"] is None


@pytest.mark.parametrize(
    "edit", ["expense", "principal", "debt", "funding", "date", "partial"]
)
def test_held_split_preserves_original_and_current_scope(client, edit):
    url, p, debt, _ = setup(client)
    p.update(first_due=DUE, regular="30", extra="0")
    sid = int(url.split("/")[3])
    bank = p["account_ids"][0]
    other = account(client, "다른 통장", "asset")
    liability = account(client, "별도 부채", "liability")
    meal = account(client, "식비", "expense")
    transfer(client, meal, bank, 7, START)
    path, plan = add_plan(client, sid, (bank, -33), (debt, 30), (meal, 3))
    receipt = freeze(client, bank, "planned", 33)
    assert "분개" in str(read(client, url, p, 400))
    original = plan["postings"]
    amended = [dict(row) for row in original]
    if edit in ("expense", "principal", "partial"):
        amended[0]["amount"] = -34
        amended[1 if edit == "principal" else 2]["amount"] += 1
    elif edit == "debt":
        amended[1]["account_id"] = liability
    elif edit == "funding":
        amended[0]["account_id"] = other
    if edit == "partial":
        settle(client, receipt, transfer(client, meal, bank, 3, START), bank, 3)
    assert client.put(
        path,
        json=dict(plan, postings=amended, date="2026-02-11" if edit == "date" else DUE),
    ).is_success
    before = snapshot(client)
    assert "분개" in str(read(client, url, p, 400))
    assert snapshot(client) == before
    # Restoring the split re-establishes its alias, not proof of an interest charge.
    assert client.put(path, json=dict(plan, scenario_version=3)).is_success
    assert "분개" in str(read(client, url, p, 400))


@pytest.mark.parametrize(
    "scope", ["bank", "debt", "sibling", "later", "ancestor", "new_debt", "new_bank"]
)
def test_only_related_held_plans_stop_a_comparison(client, scope):
    url, p, debt, _ = setup(client)
    p.update(first_due=DUE, regular="30", extra="0")
    sid = int(url.split("/")[3])
    bank = p["account_ids"][0]
    other = account(client, "다른 통장", "asset")
    liability = account(client, "별도 부채", "liability")
    meal = account(client, "식비", "expense")
    source = other if scope in ("bank", "new_bank") else bank
    target = liability if scope in ("debt", "new_debt") else debt
    path, plan = add_plan(client, sid, (source, -33), (target, 30), (meal, 3))
    freeze(client, source, "planned", 33)
    if scope == "new_bank":
        plan["postings"][0]["account_id"] = bank
    if scope == "new_debt":
        plan["postings"][1]["account_id"] = debt
    plan["postings"][0]["amount"] = -34
    plan["postings"][2]["amount"] = 4
    assert client.put(path, json=plan).is_success
    if scope == "later":
        p["first_due"] = "2026-02-11"
    if scope in ("sibling", "ancestor"):
        child = branch(client, sid if scope == "ancestor" else 1)
        url = f"/api/scenarios/{child}/payoff-preview"
    if scope in ("ancestor", "new_debt", "new_bank"):
        assert "분개" in str(read(client, url, p, 400))
    else:
        assert read(client, url, p)["baseline"]["closing_balance"] == "9"


def test_held_split_keeps_the_confirmed_settlement_day(client):
    url, p, debt, _ = setup(client)
    p.update(first_due="2026-02-11", regular="30", extra="0")
    bank = p["account_ids"][0]
    meal = account(client, "식비", "expense")
    path, plan = add_plan(
        client, int(url.split("/")[3]), (bank, -33), (debt, 30), (meal, 3)
    )
    freeze(client, bank, "planned", 33, day=p["first_due"])
    assert "분개" in str(read(client, url, p, 400))
    plan["postings"][0]["amount"] = -34
    plan["postings"][2]["amount"] = 4
    assert client.put(path, json=plan).is_success
    assert "분개" in str(read(client, url, p, 400))


def test_deleted_alias_cannot_attach_to_a_new_expense_with_the_same_number(client):
    url, p, debt, _ = setup(client)
    p.update(first_due=DUE, regular="30", extra="0")
    sid = int(url.split("/")[3])
    bank = p["account_ids"][0]
    meal = account(client, "식비", "expense")
    path, plan = add_plan(client, sid, (bank, -33), (debt, 30), (meal, 3))
    freeze(client, bank, "planned", 33)
    plan["postings"][0]["amount"] = -34
    plan["postings"][2]["amount"] = 4
    assert client.put(path, json=plan).is_success
    read(client, url, p, 400)
    assert client.delete(path, headers={"If-Match": f'"scenario-{sid}-v3"'}).is_success
    deleted = read(client, url, p)
    assert any("예정 거래가 없어" in note for note in deleted["warnings"])
    assert deleted["baseline"]["closing_balance"] == "9"
    replacement = client.post(
        path.rsplit("/", 1)[0],
        json=dict(
            plan,
            scenario_version=4,
            postings=[
                dict(account_id=bank, amount=-12),
                dict(account_id=meal, amount=12),
            ],
        ),
    )
    assert replacement.is_success and replacement.json()["transaction"]["id"] == int(
        path.split("/")[-1]
    )
    updated = read(client, url, p)
    assert updated["baseline"]["closing_balance"] == "-3"
    assert updated["baseline"]["first_shortage_date"] == DUE


@pytest.mark.parametrize("kind", ["recurring_rule", "planned"])
@pytest.mark.parametrize("variant", ["fee", "same_total", "settlement", "ancestor"])
def test_split_alias_stops_review_until_separated(client, kind, variant):
    url, p, debt, _ = setup(client)
    day = "2026-02-12" if variant == "settlement" else DUE
    p.update(first_due=day, regular="30", extra="0")
    bank = p["account_ids"][0]
    food = account(client, "식비", "expense")
    transfer(client, food, bank, 7, START)
    sid = int(url.split("/")[3])
    card_rule(client, dict(cash=bank, card=debt), start_date=DUE)
    path, plan = add_plan(client, sid, (bank, -30), (debt, 30))
    receipt = freeze(client, bank, kind, day=day)
    if variant == "ancestor":
        sid = branch(client, sid)
        url = f"/api/scenarios/{sid}/payoff-preview"
    review = read(client, url, p)
    key = f"commitment/{receipt['id']}"
    assert compare_review(client, url, p, review)["baseline"]["closing_balance"] == "2"
    principal = 26 if variant == "same_total" else 30
    change = dict(
        plan,
        postings=[
            dict(account_id=bank, amount=-principal - 4),
            dict(account_id=debt, amount=principal),
            dict(account_id=food, amount=4),
        ],
    )
    assert client.put(path, json=change).is_success
    before = snapshot(client)
    index = int(day[-2:]) - 1
    month = cash_month(client, [bank], sid, as_of_date=START)
    assert any("보류" in text for text in month["warnings"])
    expected = ("-30", "12") if kind == "recurring_rule" else ("0", "42")
    assert (
        month["days"][index]["confirmed"],
        month["days"][index]["balance"],
    ) == expected
    close = cash_month(client, [bank], sid, as_of_date=day)["days"][index]
    assert close["actual_close"] == "42"
    assert (close["today_unsettled"], close["balance"]) == expected
    for selection in (
        dict(review=review["token"], replace=[key]),
        {},
        dict(replace=[key]),
    ):
        error = read(client, url, p, 400, **selection)
        assert key in str(error) and "분개" in str(error)
    assert snapshot(client) == before

    assert client.put(path, json=dict(plan, scenario_version=3)).is_success
    restored = compare_review(client, url, p, read(client, url, p))
    assert restored["baseline"]["closing_balance"] == "2"
    expense = dict(
        plan,
        scenario_version=4,
        date=day,
        description="식비",
        postings=[dict(account_id=bank, amount=-4), dict(account_id=food, amount=4)],
    )
    assert client.post(path.rsplit("/", 1)[0], json=expense).is_success
    result = compare_review(client, url, p, read(client, url, p))
    assert result["baseline"]["closing_balance"] == "-2"
    assert result["baseline"]["first_shortage_date"] == day
    assert result["payoff"] == result["baseline"]


@pytest.mark.parametrize(
    "scope,expected",
    [
        ("bank", "9"),
        ("debt", "-21"),
        ("date", "-21"),
        ("sibling", "9"),
        ("single", "9"),
    ],
)
def test_recurring_confirmation_survives_unrelated_or_simple_alias_edit(
    client, scope, expected
):
    url, p, debt, _ = setup(client)
    p.update(
        first_due="2026-02-12" if scope == "date" else DUE, regular="30", extra="0"
    )
    bank = p["account_ids"][0]
    source = account(client, "다른 통장", "asset") if scope == "bank" else bank
    target = account(client, "다른 부채", "liability") if scope == "debt" else debt
    sid = int(url.split("/")[3])
    card_rule(client, dict(cash=source, card=target), start_date=DUE)
    path, plan = add_plan(client, sid, (source, -30), (target, 30))
    freeze(client, source, "recurring_rule")
    if scope == "sibling":
        sid = branch(client, 1)
        url = f"/api/scenarios/{sid}/payoff-preview"
    prior = read(client, url, p)
    plan["postings"][0]["amount"] = -34
    if scope == "single":
        plan["postings"][1]["amount"] = 34
    else:
        plan["postings"].append(
            dict(account_id=account(client, "식비", "expense"), amount=4)
        )
    assert client.put(path, json=plan).is_success
    fresh = read(client, url, p)
    for review in (prior, fresh):
        result = compare_review(client, url, p, review)
        assert result["baseline"]["closing_balance"] == expected
