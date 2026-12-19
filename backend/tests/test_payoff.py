from contextlib import closing

import pytest
import test_api
from test_allocations import transfer
from test_live_projection import post
from test_loans import change, command, link, save
from test_scenario_lifecycle import account, create

from moneymap.adapters.sqlite import connect

client = test_api.client


def setup(client, rate="120", opening="100"):
    bank = account(client, "은행", "asset")
    debt = account(client, "대출", "liability")
    transfer(client, bank, account(client, "급여", "income"), 49, "2026-02-01")
    loan = save(client, command(debt, opening_principal=opening, credit_limit=None))
    if rate:
        loan = change(
            client, loan, "rate", effective_date="2026-02-01", annual_rate=rate
        )
    sid = create(client)["id"]
    params = dict(
        loan_id=loan["id"],
        account_ids=[bank],
        as_of_date="2026-02-01",
        extra_date="2026-02-01",
        extra="50",
        regular="0",
        first_due="2026-02-28",
        through="2026-02-28",
        basis="monthly",
    )
    return f"/api/scenarios/{sid}/payoff-preview", params, debt, loan


def read(client, url, params, status=200, **changes):
    response = client.get(url, params=params | changes)
    assert response.status_code == status, response.text
    return response.json()


def snapshot(client):
    with closing(connect(client.app.state.db_path)) as conn:
        return list(conn.iterdump())


def test_example_replay_and_read_only(client):
    url, p, _, _ = setup(client)
    before = snapshot(client)
    report = read(client, url, p)
    assert report == read(client, url, p)
    assert report["saved_interest"] == "5"
    assert report["rates"] == [{"effective_date": "2026-02-01", "annual_rate": "120"}]
    base, plan = report["baseline"], report["payoff"]
    assert (base["interest"], plan["interest"]) == ("10", "5")
    assert base["first_shortage_date"] is None
    assert plan["first_shortage_date"] == "2026-02-01"
    assert (base["closing_balance"], plan["closing_balance"]) == ("39", "-6")
    assert report["days"][0]["payoff"] == "-1"
    assert report["actual_close"] == "49"
    zero = read(client, url, p, extra="0")
    assert zero["baseline"] == zero["payoff"]
    assert all(day["baseline"] == day["payoff"] for day in zero["days"])
    read(client, url, p, 400, extra="101")
    assert snapshot(client) == before


def test_leap_actual_rate_changes_and_end_of_month(client):
    url, p, _, loan = setup(client, "36.5", "1000")
    change(client, loan, "rate", effective_date="2028-02-21", annual_rate="73")
    result = read(
        client,
        url,
        p,
        as_of_date="2028-02-01",
        first_due="2028-02-29",
        through="2028-03-31",
        basis="actual",
        extra_date="2028-02-11",
        extra="500",
    )
    feb, mar = result["periods"]
    # 1000 at 36.5% costs 1 per day. 20 + 8*2 vs 10 + 10/2 + 8.
    assert (feb["baseline_interest"], feb["payoff_interest"]) == ("36", "23")
    assert (mar["date"], mar["payoff_interest"]) == ("2028-03-31", "31")
    assert result["saved_interest"] == "44"


def test_floor_only_once_and_full_payment_does_not_erase_accrual(client):
    url, p, _, loan = setup(client, "21.9", "1000")
    change(client, loan, "rate", effective_date="2026-02-02", annual_rate="25.55")
    result = read(
        client,
        url,
        p,
        basis="actual",
        extra_date="2026-02-03",
        extra="1000",
        first_due="2026-02-04",
    )
    # 0.6+0.7+0.7 vs 0.6+0.7
    assert (result["baseline"]["interest"], result["payoff"]["interest"]) == ("2", "1")
    assert result["payoff"]["remaining"] == "0"


@pytest.mark.parametrize(
    ("mode", "payments", "interest"),
    [
        ("shorten", ["30", "30", "0", "0"], "9"),
        ("reduce", ["15", "15", "15", "15"], "14"),
    ],
)
def test_schedule_modes_and_last_payment(client, mode, payments, interest):
    url, p, _, _ = setup(client)
    result = read(
        client, url, p, regular="30", strategy=mode, through="2026-05-31", extra="40"
    )
    assert [row["payoff_principal"] for row in result["periods"]] == payments
    assert [row["baseline_principal"] for row in result["periods"]] == [
        "30",
        "30",
        "30",
        "10",
    ]
    assert result["payoff"]["interest"] == interest
    assert result["baseline"]["interest"] == "22"
    assert result["payoff"]["remaining"] == "0"


def test_due_day_regular_precedes_extra_and_later_rate_cannot_fill_gap(client):
    url, p, _, loan = setup(client, None)
    loan = change(client, loan, "rate", effective_date="2026-02-02", annual_rate="120")
    assert "금리" in str(read(client, url, p, 400))
    change(client, loan, "rate", effective_date="2026-02-01", annual_rate="120")
    read(client, url, p, 400, extra_date=p["first_due"], regular="51")
    result = read(client, url, p, extra_date=p["first_due"], regular="50")
    assert result["payoff"]["interest"] == "10"
    assert result["payoff"]["remaining"] == "0"
    for changes in [
        dict(extra_date="2026-01-31"),
        dict(through="2026-01-31"),
        dict(first_due="2026-01-30"),
    ]:
        read(client, url, p, 400, **changes)


def test_only_reviewed_occurrence_replaced_and_stale_review_refused(client):
    url, p, debt, _ = setup(client)
    bank = p["account_ids"][0]
    sid = int(url.split("/")[3])
    other = account(client, "기타 계약", "liability")
    for target in (other, debt, debt):
        post(client, sid, p["first_due"], [(bank, -10), (target, 10)], "동일")
    before = snapshot(client)
    review = read(client, url, p)
    assert "days" not in review
    first, second = review["candidates"]
    assert first["source_key"] != second["source_key"]
    selected = dict(review=review["token"], replace=[second["source_key"]])
    result = read(client, url, p, **selected)
    assert result["baseline"]["closing_balance"] == "19"
    assert result["periods"][0]["source_key"] == second["source_key"]
    read(client, url, p, 400, review=review["token"], replace=["planned/999"])
    read(
        client,
        url,
        p,
        400,
        review=review["token"],
        replace=[first["source_key"], second["source_key"]],
    )
    assert snapshot(client) == before
    post(client, sid, p["first_due"], [(bank, -20), (debt, 20)])
    read(client, url, p, 400, **selected)


def test_stale_allocation_stops_and_paid_statement_consumes_planned_once(client):
    from test_transaction_edit import body, put

    url, p, debt, loan = setup(client)
    bank = p["account_ids"][0]
    day = p["first_due"]
    p["regular"] = "10"
    post(client, int(url.split("/")[3]), day, [(bank, -10), (debt, 10)])
    loan = change(
        client,
        loan,
        "statement",
        statement_date=day,
        statement_balance="90",
        principal="10",
        interest="0",
    )
    txn = transfer(client, debt, bank, 10, p["as_of_date"])
    change(client, loan, "allocate", statement_date=day, **link(txn, debt, 10))
    review = read(client, url, p)
    result = read(
        client,
        url,
        p,
        review=review["token"],
        replace=[review["candidates"][0]["source_key"]],
    )
    assert result["baseline"]["closing_balance"] == "39"
    assert result["baseline"]["remaining"] == "90"
    assert result["periods"][0]["baseline_interest"] == "0"
    assert put(client, txn, dict(body(txn), description="수정")).is_success
    assert "연결" in str(read(client, url, p, 400))


def test_as_of_due_requires_statement_then_uses_unpaid_amount_only(client):
    url, p, debt, loan = setup(client)
    p.update(first_due=p["as_of_date"], regular="10", extra="90", through="2026-02-01")
    assert "명세" in str(read(client, url, p, 400))
    loan = change(
        client,
        loan,
        "statement",
        statement_date=p["first_due"],
        statement_balance="90",
        principal="10",
        interest="3",
    )
    txn = transfer(client, debt, p["account_ids"][0], 4, p["as_of_date"])
    change(
        client, loan, "allocate", statement_date=p["first_due"], **link(txn, debt, 4)
    )
    result = read(client, url, p)
    assert result["actual_close"] == "45"
    assert result["periods"][0]["baseline_principal"] == "6"
    assert result["baseline"]["closing_balance"] == "36"
    assert result["payoff"]["closing_balance"] == "-54"


@pytest.mark.parametrize(("manual", "amount"), [(False, 10), (True, 10), (False, 30)])
def test_early_settlement_requires_same_payment_evidence(client, manual, amount):
    from uuid import uuid4

    from test_cash_month import freeze
    from test_commitments import card_rule
    from test_commitments import save as commit

    url, p, debt, loan = setup(client)
    p.update(first_due="2026-02-10", regular="30")
    bank = p["account_ids"][0]
    if manual:
        from test_commitments import schedule

        receipt = commit(
            client,
            schedule(
                account_id=bank, due_date=p["first_due"], settlement_date=p["first_due"]
            ),
        )
    else:
        card_rule(client, {"card": debt, "cash": bank}, start_date=p["first_due"])
        receipt = freeze(client, bank, "recurring_rule")
    txn = transfer(client, debt, bank, amount, p["as_of_date"])
    commit(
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
    assert "연결" in str(read(client, url, p, 400))
    loan = change(
        client,
        loan,
        "statement",
        statement_date=p["first_due"],
        statement_balance="70",
        principal="30",
        interest="0",
    )
    change(
        client,
        loan,
        "allocate",
        statement_date=p["first_due"],
        **link(txn, debt, amount),
    )
    if amount == 30:
        result = read(client, url, p)
    else:
        review = read(client, url, p)
        key = f"commitment/{receipt['id']}"
        assert review["candidates"][0]["source_key"] == key
        assert review["candidates"][0]["required"] is True
        read(client, url, p, 400, review=review["token"])
        result = read(client, url, p, review=review["token"], replace=[key])
    assert result["baseline"]["closing_balance"] == "19"
    assert result["payoff"]["remaining"] == "20"


def test_scope_lineage_today_and_carry(client):
    url, p, debt, _ = setup(client)
    bank = p["account_ids"][0]
    other = account(client, "저축", "asset")
    parent = int(url.split("/")[3])
    child = client.post(
        "/api/scenarios",
        json=dict(name="자식", fork_date="2026-02-02", base_scenario_id=parent),
    ).json()["scenario"]["id"]
    post(client, parent, "2026-02-01", [(bank, -3), (other, 3)])
    post(
        client,
        child,
        "2026-03-01",
        [(bank, -6), (account(client, "지출", "expense"), 6)],
    )
    post(client, create(client, "형제")["id"], "2026-02-03", [(bank, -99), (debt, 99)])
    url = f"/api/scenarios/{child}/payoff-preview"
    report = read(client, url, p, through="2026-03-31")
    assert report["actual_close"] == "49"
    assert report["days"][0]["baseline"] == "46"
    assert report["days"][28]["baseline"] == "30"
    assert report["days"][28]["payoff"] == "-15"
    assert (
        read(client, url, p, account_ids=[bank, other])["days"][0]["baseline"] == "49"
    )
    read(client, url, p, 400, account_ids=[debt])


@pytest.mark.parametrize("refund", [10, 30])
def test_refund_and_cancelled_installment_are_never_replaced(client, refund):
    from test_cash_month import freeze
    from test_installments import (
        allocate,
        plans,
        purchase,
        transaction,
    )
    from test_installments import (
        setup as installment,
    )

    url, p, _, _ = setup(client)
    accounts = installment(client)
    purchase(
        client,
        accounts,
        date="2026-01-01",
        first_due_date="2026-02-10",
        months=2,
        principal=60,
    )
    row = plans(client)[0]["installments"][0]["id"]
    freeze(client, accounts["cash"], "installment")
    txn = transaction(
        client, accounts["card"], accounts["expense"], refund, date="2026-02-01"
    )
    assert allocate(client, txn, [(row, refund)], kind="refund").is_success
    report = read(
        client,
        url,
        p,
        first_due="2026-02-10",
        account_ids=[*p["account_ids"], accounts["cash"]],
    )
    assert report["baseline"]["closing_balance"] == str(9 + refund)
    assert report["payoff"]["closing_balance"] == str(-36 + refund)


def test_unassigned_same_day_payment_is_not_zero_and_requires_review(client):
    url, p, debt, loan = setup(client)
    bank = p["account_ids"][0]
    txn = transfer(client, debt, bank, 10, p["as_of_date"])
    change(client, loan, "allocate", **link(txn, debt, 10))
    assert "명세" in str(
        read(client, url, p, 400, regular="10", first_due=p["as_of_date"])
    )
    report = read(client, url, p, regular="10")
    assert report["opening_principal"] == "90"
    assert any("명세" in warning for warning in report["warnings"])


def test_off_schedule_debt_expense_retained_and_manual_requires_explicit_key(client):
    from test_commitments import save as commit
    from test_commitments import schedule

    url, p, debt, _ = setup(client)
    bank = p["account_ids"][0]
    post(client, int(url.split("/")[3]), "2026-02-05", [(bank, -7), (debt, 7)])
    receipt = commit(
        client,
        schedule(
            account_id=bank,
            amount="10",
            due_date=p["first_due"],
            settlement_date=p["first_due"],
        ),
    )
    review = read(client, url, p)
    key = f"commitment/{receipt['id']}"
    assert [c["source_key"] for c in review["candidates"]] == [key]
    read(client, url, p, 400, replace=[key])
    kept = read(client, url, p, review=review["token"])
    assert kept["baseline"]["closing_balance"] == "22"
    result = read(client, url, p, review=review["token"], replace=[key])
    assert result["baseline"]["closing_balance"] == "32"
    assert any("별도" in warning for warning in result["warnings"])


def test_split_never_discards_other_spending_and_no_float_rounding(client):
    url, p, debt, _ = setup(
        client, rate="11.999999999999999999", opening="9007199254740993"
    )
    report = read(client, url, p, extra="9007199254740992")
    assert report["baseline"]["interest"] == "90071992547409"
    assert report["payoff"]["remaining"] == "1"
    bank = p["account_ids"][0]
    post(
        client,
        int(url.split("/")[3]),
        p["first_due"],
        [(bank, -12), (debt, 10), (account(client, "별도", "expense"), 2)],
    )
    assert "분개" in str(read(client, url, p, 400))


def test_reduced_schedule_skips_prepaid_period_and_includes_input_identity(client):
    url, p, debt, loan = setup(client)
    p.update(regular="25", extra="15", through="2026-05-31", strategy="reduce")
    loan = change(
        client,
        loan,
        "statement",
        statement_date=p["first_due"],
        statement_balance="75",
        principal="25",
        interest="0",
    )
    txn = transfer(client, debt, p["account_ids"][0], 25, p["as_of_date"])
    change(
        client, loan, "allocate", statement_date=p["first_due"], **link(txn, debt, 25)
    )
    result = read(client, url, p)
    assert [row["payoff_principal"] for row in result["periods"]] == [
        "0",
        "20",
        "20",
        "20",
    ]
    assert result["inputs"]["extra"] == "15"
    assert result["inputs"]["strategy"] == "reduce"
    assert result["scenario_id"] == int(url.split("/")[3])


def test_replaced_plan_rechecks_version_even_if_amount_is_unchanged(client):
    url, p, debt, _ = setup(client)
    path = url.replace("payoff-preview", "planned-transactions")
    body = dict(
        date=p["first_due"],
        description="원금",
        scenario_version=1,
        postings=[
            dict(account_id=p["account_ids"][0], amount=-10),
            dict(account_id=debt, amount=10),
        ],
    )
    tid = client.post(path, json=body).json()["transaction"]["id"]
    review = read(client, url, p)
    body["scenario_version"] = 2
    assert client.put(f"{path}/{tid}", json=body).is_success
    read(client, url, p, 400, review=review["token"], replace=[f"planned/{tid}"])
