from contextlib import closing
from datetime import date
from uuid import uuid4

import pytest
import test_api
from test_commitments import card_rule, confirm, report, save, schedule
from test_installment_costs import split, statement_purchase
from test_installments import allocate, plans, purchase, setup, transaction
from test_live_projection import post
from test_scenario_lifecycle import account, create
from test_transaction_edit import body as edit_body, detail, put

from moneymap.adapters.sqlite import connect
from moneymap.adapters.sqlite.cash_month import cash_month_events, cash_month_report
from moneymap.domain.cash_month import CashEvent, cash_month

client = test_api.client
AS_OF = date(2026, 2, 2)


def freeze(client, bank, kind, amount=30, day="2026-02-10"):
    group, option = next(
        (group, option)
        for group in report(client, month="2026-02")["candidates"]
        for option in group["options"]
        if option["kind"] == kind and option["account_id"] == bank
    )
    receipt = save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month="2026-02",
            token=group["token"],
            source_key=option["key"],
        ),
    )
    return save(
        client,
        schedule(
            **receipt,
            account_id=bank,
            amount=str(amount),
            due_date="2026-02-10",
            settlement_date=day,
        ),
    )


def test_confirmed_rule_materialized_only_once(client):
    accounts = setup(client)
    bank = accounts["cash"]
    card_rule(client, accounts, start_date="2026-02-10")
    freeze(client, bank, "recurring_rule")
    assert client.post("/api/materialize").json()["created"] == 1
    assert read(client, [bank])["days"][9]["confirmed"] == "-30"
    day = read(client, [bank], as_of_date="2026-02-10")["days"][9]
    assert (day["actual_close"], day["today_unsettled"], day["balance"]) == (
        "-30",
        "0",
        "-30",
    )
    assert not read(client, [bank], as_of_date="2026-02-11")["overdue_unsettled"]


def test_changed_automatic_destination_needs_review_instead_of_payment(client):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "저축", "asset")
    card_rule(
        client, accounts, start_date="2026-02-10", to_account_id=accounts["expense"]
    )
    freeze(client, bank, "recurring_rule", day="2026-02-15")
    (generated,) = client.post("/api/materialize").json()["transactions"]
    original = detail(client, generated["id"])
    change = edit_body(original)
    next(leg for leg in change["postings"] if leg["amount"] > 0)["account_id"] = other
    assert put(client, original, change).is_success
    before = read(client, [bank, other])
    assert before["days"][14]["confirmed"] == "-30" and not before["warnings"]
    result = read(client, [bank, other], as_of_date="2026-02-10")
    assert result["days"][9]["actual_close"] == "0"
    assert any("확인" in warning and "30" in warning for warning in result["warnings"])
    assert result["days"][14]["confirmed"] == "0"
    assert not read(
        client, [account(client, "외부", "asset")], as_of_date="2026-02-10"
    )["warnings"]


@pytest.mark.parametrize("total", [30, 10700])
@pytest.mark.parametrize("prior", [False, True])
def test_payment_overlap_before_and_after_confirmation(client, total, prior):
    dates = dict(date="2026-01-01", first_due_date="2026-02-10")
    if total == 30:
        accounts = setup(client)
        purchase(client, accounts, months=2, principal=60, **dates)
        row = plans(client)[0]["installments"][0]["id"]
    else:
        accounts, row = statement_purchase(client, **dates)
    bank = accounts["cash"]
    if not prior:
        receipt = freeze(client, bank, "installment", total)
    txn = transaction(client, accounts["card"], bank, 10, date="2026-02-02")
    allocation = allocate(client, txn, [(row, 10)])
    assert allocation.is_success, allocation.text
    if prior:
        receipt = freeze(client, bank, "installment", total - 10)
    else:
        assert read(client, [bank])["days"][9]["confirmed"] == str(10 - total)
    (posting,) = report(client, transaction_id=txn)["postings"]
    save(
        client,
        dict(
            **receipt,
            request_id=str(uuid4()),
            stage="settlement",
            transaction_id=txn,
            transaction_version=posting["transaction_version"],
            posting_id=posting["posting_id"],
            allocated_amount="10",
        ),
    )
    for day in ("2026-02-01", "2026-02-02"):
        assert read(client, [bank], as_of_date=day)["baseline"][
            "closing_balance"
        ] == str(-total)


@pytest.mark.parametrize("prior,amount", [(False, 10), (False, 30), (True, 10)])
def test_installment_refund_only_reduces_debt_from_refund_date(client, prior, amount):
    accounts = setup(client)
    bank = accounts["cash"]
    purchase(
        client,
        accounts,
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-02-10",
    )
    row = plans(client)[0]["installments"][0]["id"]
    if not prior:
        freeze(client, bank, "installment")
    txn = transaction(
        client, accounts["card"], accounts["expense"], amount, date="2026-02-02"
    )
    assert allocate(client, txn, [(row, amount)], kind="refund").is_success
    if prior:
        freeze(client, bank, "installment", 20)
    assert (
        read(client, [bank], as_of_date="2026-02-01")["days"][9]["confirmed"] == "-30"
    )
    result = read(client, [bank])
    assert (
        result["days"][9]["confirmed"]
        == result["baseline"]["closing_balance"]
        == str(amount - 30)
    )
    assert result["baseline"]["first_shortage_date"] == (
        None if amount == 30 else "2026-02-10"
    )


@pytest.mark.parametrize("prior", [False, True])
def test_interest_refund_before_and_after_confirmation(client, prior):
    accounts, row = statement_purchase(
        client, date="2026-01-01", first_due_date="2026-02-10"
    )
    bank = accounts["cash"]
    charge = transaction(
        client, accounts["interest"], accounts["card"], 600, date="2026-02-01"
    )
    assert split(client, charge, "charge", row, interest=600).is_success
    if not prior:
        freeze(client, bank, "installment", 10700)
    refund = transaction(
        client, accounts["card"], accounts["interest"], 600, date="2026-02-02"
    )
    assert split(
        client, refund, "charge_refund", row, interest=600, interest_charge_id=charge
    ).is_success
    if prior:
        freeze(client, bank, "installment", 10100)
    assert (
        read(client, [bank], as_of_date="2026-02-01")["baseline"]["closing_balance"]
        == "-10700"
    )
    assert read(client, [bank])["baseline"]["closing_balance"] == "-10100"


def link_cash(client, receipt, txn, amount, stage="settlement"):
    (posting,) = report(client, transaction_id=txn)["postings"]
    return save(
        client,
        dict(
            **receipt,
            request_id=str(uuid4()),
            stage=stage,
            transaction_id=txn,
            transaction_version=posting["transaction_version"],
            posting_id=posting["posting_id"],
            allocated_amount=str(amount),
        ),
    )


def cash_events(client, sid, ids, day=2):
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        events, _ = cash_month_events(
            conn, sid, AS_OF.replace(day=day), date(2026, 2, 28), ids
        )
        assert conn.total_changes == 0
        return events


def test_payment_transfer_does_not_settle_cash_twice(client):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "결제통장", "asset")
    transaction(client, bank, account(client, "수입", "income"), 25, date="2026-01-31")
    receipt = save(client, schedule(account_id=other, settlement_date="2026-02-15"))
    payment = transaction(client, other, bank, 10, date="2026-02-02")
    receipt = link_cash(client, receipt, payment, 10, "payment")
    assert report(client, month="2026-02")["cash"] == {"2026-02-15": "30"}
    settlement = transaction(client, accounts["expense"], other, 10, date="2026-02-03")
    link_cash(client, receipt, settlement, 10)
    assert report(client, month="2026-02")["cash"] == {"2026-02-15": "20"}
    for day, close, remaining in [(2, "25", -30), (3, "15", -20)]:
        result = read(client, [bank, other], as_of_date=f"2026-02-0{day}")
        assert result["days"][day - 1]["actual_close"] == close
        assert result["days"][14]["confirmed"] == str(remaining)
        assert (
            result["baseline"]
            == result["scenario"]
            == dict(
                closing_balance="-5",
                first_shortage_date="2026-02-15",
                maximum_shortage="5",
            )
        )
        assert cash_events(client, 1, [bank, other], day) == [
            CashEvent(
                date(2026, 2, 15), f"commitment/{receipt['id']}", confirmed=remaining
            )
        ]


def test_card_use_is_not_a_cash_settlement(client):
    accounts = setup(client)
    bank = accounts["cash"]
    receipt = save(client, schedule(account_id=bank, settlement_date="2026-02-10"))
    txn = transaction(
        client, accounts["expense"], accounts["card"], 30, date="2026-02-02"
    )
    (posting,) = report(client, transaction_id=txn)["postings"]
    save(
        client,
        dict(
            **receipt,
            request_id=str(uuid4()),
            stage="payment",
            transaction_id=txn,
            transaction_version=posting["transaction_version"],
            posting_id=posting["posting_id"],
            allocated_amount="30",
        ),
    )
    assert read(client, [bank])["days"][9]["confirmed"] == "-30"


def test_unconfirmed_cost_warning_before_first_statement(client):
    accounts, _ = statement_purchase(
        client,
        date="2026-01-01",
        first_due_date="2026-02-10",
        statement_date="2026-02-03",
    )
    bank = accounts["cash"]
    assert any("미확인 이자" in line for line in read(client, [bank])["warnings"])
    assert not read(client, [bank], as_of_date="2026-02-03")["warnings"]


def test_replaceable_cash_events_keep_only_live_amounts_and_source_keys(client):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    post(client, sid, "2026-02-10", [(bank, -30), (accounts["card"], 30)])
    receipt = freeze(client, bank, "planned")
    card_rule(client, accounts, 8, schedule="monthly:5", start_date="2026-02-01")
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        events, _ = cash_month_events(conn, sid, AS_OF, date(2026, 2, 28), {bank})
        assert [event.date.day for event in events] == [5, 10]
        assert events[0].source_key.startswith("recurring_rule/")
        assert events[1].source_key == f"commitment/{receipt['id']}"
        assert events[1].aliases[0].startswith("planned/")
        assert events[1].confirmed == -30
        assert conn.total_changes == 0


def test_dates_and_scenario_validation(client):
    for month, day, sid, status in [
        ("2026-2", "2026-02-02", 1, 422),
        ("2026-02", "2026-02-29", 1, 422),
        ("0000-01", "2026-02-02", 1, 400),
        ("9999-12", "2026-02-02", 1, 400),
        ("2026-02", "2026-02-02", 99999, 404),
    ]:
        response = client.get(
            f"/api/scenarios/{sid}/cash-month", params=dict(month=month, as_of_date=day)
        )
        assert response.status_code == status, response.text


def test_exact_opening_exceeds_sqlite_integer(client):
    banks = []
    for index in range(2):
        bank = account(client, f"은행{index}", "asset")
        income = account(client, f"급여{index}", "income")
        banks.append(bank)
        with closing(connect(client.app.state.db_path)) as conn, conn:
            txn = conn.execute(
                "INSERT INTO transactions(scenario_id,date,description) VALUES(1,'2026-01-31','합성 이월')"
            ).lastrowid
            conn.executemany(
                "INSERT INTO postings(txn_id,account_id,amount) VALUES(?,?,?)",
                [(txn, income, -(2**62)), (txn, bank, 2**62)],
            )
            conn.execute("UPDATE transactions SET posted=1 WHERE id=?", (txn,))
    assert read(client, banks)["opening_balance"] == "9223372036854775808"


def test_only_selected_cash_flows_affect_balances_and_unassigned_are_visible(client):
    bank = account(client, "통장", "asset")
    other = account(client, "다른 통장", "asset")
    save(client, schedule(account_id=other, settlement_date="2026-02-03"))
    save(client, schedule(settlement_date="2026-02-03"))
    result = read(client, [bank])
    assert [row["amount"] for row in result["unassigned"]] == ["30"]
    assert result["baseline"]["closing_balance"] == "0"
    assert result["scenario"]["first_shortage_date"] is None


def test_frozen_installment_does_not_consume_scenario_bill_capacity(client):
    accounts = setup(client)
    bank = accounts["cash"]
    for title in ("미확정", "확정"):
        purchase(
            client,
            accounts,
            description=title,
            date="2026-01-01",
            months=2,
            principal=60,
            first_due_date="2026-02-10",
        )
    sid = create(client)["id"]
    rule = client.post(
        f"/api/scenarios/{sid}/rules",
        json=dict(
            scenario_version=1,
            description="대안 카드 청구",
            amount=30,
            from_account_id=bank,
            to_account_id=accounts["card"],
            schedule="monthly:10",
            start_date="2026-02-01",
        ),
    )
    assert rule.status_code == 201, rule.text
    group = next(
        item
        for item in report(client, month="2026-02")["candidates"]
        if item["options"][0]["title"] == "확정"
    )
    receipt = save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month="2026-02",
            token=group["token"],
            source_key=group["options"][0]["key"],
        ),
    )
    save(client, schedule(**receipt, account_id=bank, settlement_date="2026-02-15"))
    data = read(client, [bank], sid)
    assert data["baseline"]["closing_balance"] == "-60"
    assert data["scenario"]["closing_balance"] == "-60"


@pytest.mark.parametrize("bill, expected", [(30, "-30"), (20, "-30"), (40, "-40")])
def test_confirmed_installment_covers_only_matching_scenario_bill(
    client, bill, expected
):
    accounts = setup(client)
    bank = accounts["cash"]
    purchase(
        client,
        accounts,
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-02-10",
    )
    sid = create(client)["id"]
    response = client.post(
        f"/api/scenarios/{sid}/rules",
        json=dict(
            scenario_version=1,
            description="비교 청구",
            amount=bill,
            from_account_id=bank,
            to_account_id=accounts["card"],
            schedule="monthly:10",
            start_date="2026-02-01",
        ),
    )
    assert response.status_code == 201
    freeze(client, bank, "installment")
    data = read(client, [bank], sid)
    assert data["baseline"]["closing_balance"] == "-30"
    assert data["scenario"]["closing_balance"] == expected


def test_pending_group_holds_one_duplicate_but_not_an_independent_plan(client):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    card_rule(client, accounts, start_date="2026-02-10")
    for _ in range(2):
        post(client, sid, "2026-02-10", [(bank, -30), (accounts["card"], 30)])
    assert any(
        group["status"] == "pending_duplicate"
        for group in report(client, month="2026-02")["candidates"]
    )
    result = read(client, [bank], sid)
    assert result["baseline"]["closing_balance"] == "-30"
    assert result["scenario"]["closing_balance"] == "-60"
    assert any("중복" in warning for warning in result["warnings"])
    assert not read(client, [account(client, "외부", "asset")], sid)["warnings"]


def add_plan(client, sid, *legs):
    path = f"/api/scenarios/{sid}/planned-transactions"
    body = dict(
        date="2026-02-10",
        description="예정",
        scenario_version=1,
        postings=[
            dict(account_id=account_id, amount=amount) for account_id, amount in legs
        ],
    )
    response = client.post(path, json=body)
    assert response.is_success, response.text
    return f"{path}/{response.json()['transaction']['id']}", body | dict(
        scenario_version=2
    )


def branch(client, parent, name="자식", day="2026-02-01"):
    response = client.post(
        "/api/scenarios", json=dict(name=name, fork_date=day, base_scenario_id=parent)
    )
    assert response.is_success, response.text
    return response.json()["scenario"]["id"]


@pytest.mark.parametrize("reverse", [True, False])
def test_duplicate_matching_respects_lineage_before_creation_order(client, reverse):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "저축", "asset")
    transaction(client, bank, account(client, "수입", "income"), 45, date="2026-01-31")
    card_rule(client, dict(cash=bank, card=other), 30, start_date="2026-02-10")
    parent = create(client, "부모")["id"]
    child = branch(client, parent)
    grandchild = branch(client, child, "손자", "2026-02-02")
    lineage = [parent, child, grandchild]
    for sid in reversed(lineage) if reverse else lineage:
        add_plan(client, sid, (bank, -30), (other, 30))
    original = report(client, month="2026-02")
    for ids, expected in [
        ([bank], ["15", "-15", "-45"]),
        ([other], ["30", "60", "90"]),
        ([bank, other], ["45"] * 3),
    ]:
        previous = None
        for sid, balance in zip(lineage, expected, strict=True):
            result = read(client, ids, sid)
            assert result["scenario"]["closing_balance"] == balance
            assert len(result["warnings"]) == 1 and "부모" in result["warnings"][0]
            march = read(client, ids, sid, month="2026-03")
            assert march["scenario_opening_balance"] == balance
            if previous:
                assert result["baseline"] == previous
                assert march["opening_balance"] == previous["closing_balance"]
            previous = result["scenario"]
    assert report(client, month="2026-02") == original


def test_archived_parent_stays_in_projection_but_not_public_candidates(client):
    accounts = setup(client)
    bank = accounts["cash"]
    transaction(client, bank, account(client, "수입", "income"), 45, date="2026-01-31")
    card_rule(client, accounts, start_date="2026-02-10")
    unrelated = create(client, "무관")["id"]
    parent = create(client, "부모")["id"]
    child = branch(client, parent)
    sibling = branch(client, parent, "형제")
    for sid in [unrelated, sibling, parent]:
        add_plan(client, sid, (bank, -30), (accounts["card"], 30))
    assert client.post(
        f"/api/scenarios/{unrelated}/archive", json={"version": 2}
    ).is_success
    for action, version in [(None, 2), ("archive", 2), ("restore", 3)]:
        if action:
            assert client.post(
                f"/api/scenarios/{parent}/{action}", json={"version": version}
            ).is_success
        plans = [
            option["title"]
            for group in report(client, month="2026-02")["candidates"]
            for option in group["options"]
            if option["kind"] == "planned"
        ]
        assert plans == (
            ["형제 · 예정"] if action == "archive" else ["형제 · 예정", "부모 · 예정"]
        )
        result = read(client, [bank], child)
        assert result["scenario"] == result["baseline"]
        assert result["baseline"]["closing_balance"] == "15"
        assert len(result["warnings"]) == 1 and "부모" in result["warnings"][0]
        assert [event.forecast for event in cash_events(client, child, [bank])] == [-30]


def test_sibling_never_claims_another_scenarios_duplicate(client):
    accounts = setup(client)
    bank = accounts["cash"]
    card_rule(client, accounts, start_date="2026-02-10")
    first, second = [create(client, name)["id"] for name in ("계획1", "계획2")]
    sibling, _ = add_plan(client, first, (bank, -30), (accounts["card"], 30))
    add_plan(client, second, (bank, -30), (accounts["card"], 30))
    before = read(client, [bank], second)
    assert client.delete(
        sibling, headers={"If-Match": f'"scenario-{first}-v2"'}
    ).is_success
    after = read(client, [bank], second)
    assert (
        before["scenario"]["closing_balance"]
        == after["scenario"]["closing_balance"]
        == "-30"
    )
    assert before["warnings"] == after["warnings"]
    assert sum("중복" in message for message in before["warnings"]) == 1


def test_pending_group_is_cut_off_before_future_installment_payment(client):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    purchase(
        client,
        accounts,
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-02-10",
    )
    row = plans(client)[0]["installments"][0]["id"]
    post(client, sid, "2026-02-10", [(bank, -30), (accounts["card"], 30)])
    txn = transaction(client, accounts["card"], bank, 30, date="2026-02-08")
    assert allocate(client, txn, [(row, 30)]).is_success
    result = read(client, [bank], sid)
    assert result["scenario"]["closing_balance"] == "-30"
    assert any("중복" in warning for warning in result["warnings"])


def test_unpaid_installment_warnings_are_scoped_and_conflicts_recomputed(client):
    accounts = setup(client)
    bank = accounts["cash"]
    other = account(client, "외부", "asset")
    purchase(
        client,
        accounts,
        description="지난 납부",
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-02-01",
    )
    assert any(
        "지난 납부" in warning and "30" in warning
        for warning in read(client, [bank])["warnings"]
    )
    assert not read(client, [other])["warnings"]


def test_confirmed_collision_does_not_hold_independent_next_installment(client):
    accounts = setup(client)
    bank = accounts["cash"]
    purchase(
        client,
        accounts,
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-02-10",
    )
    card_rule(client, accounts, start_date="2026-02-10")
    assert any("중복" in warning for warning in read(client, [bank])["warnings"])
    freeze(client, bank, "recurring_rule")
    result = read(client, [bank], month="2026-03", as_of_date="2026-03-02")
    assert result["days"][9]["forecast"] == "-30"
    assert not result["warnings"]


def test_reusable_read_only_snapshot_and_leap_month(client):
    bank = account(client, "통장", "asset")
    income = account(client, "급여", "income")
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute("PRAGMA query_only=ON")
        with pytest.raises(RuntimeError, match="snapshot"):
            cash_month_report(conn, 1, "2024-02", AS_OF, [bank])
        conn.execute("BEGIN")
        initial = cash_month_report(conn, 1, "2024-02", AS_OF, [bank])
        post(client, 1, "2024-02-29", [(bank, 1), (income, -1)])
        assert cash_month_report(conn, 1, "2024-02", AS_OF, [bank]) == initial
        assert len(initial["days"]) == 29 and conn.total_changes == 0
    assert read(client, [bank, bank], month="2024-02")["days"][-1]["balance"] == "1"


def test_today_counts_unpaid_installment_but_not_already_posted_rule(client):
    accounts = setup(client)
    bank = accounts["cash"]
    purchase(
        client,
        accounts,
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-02-02",
    )
    card_rule(
        client,
        {"cash": bank, "card": accounts["expense"]},
        7,
        start_date="2026-02-02",
        schedule="monthly:2",
    )
    assert read(client, [bank])["days"][1]["today_unsettled"] == "-37"
    assert client.post("/api/materialize").json()["created"] == 1
    day = read(client, [bank])["days"][1]
    assert day["actual_close"] == "-7"
    assert day["today_unsettled"] == "-30"
    assert day["balance"] == "-37"


@pytest.mark.parametrize("kind", ["recurring_rule", "installment"])
def test_changed_planned_alias_keeps_independent_confirmation(client, kind):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    if kind == "recurring_rule":
        card_rule(client, accounts, start_date="2026-02-10")
    else:
        purchase(
            client,
            accounts,
            date="2026-01-01",
            months=2,
            principal=60,
            first_due_date="2026-02-10",
        )
    path, change = add_plan(client, sid, (bank, -30), (accounts["card"], 30))
    receipt = freeze(client, bank, kind, day="2026-02-15")
    sibling = create(client, "별개 계획")["id"]
    before = read(client, [bank], sibling)
    change["postings"][0]["amount"], change["postings"][1]["amount"] = -31, 31
    assert client.put(path, json=change).is_success
    assert read(client, [bank], sibling) == before
    for scenario in (1, sid):
        result = read(client, [bank], scenario)
        assert result["days"][9]["balance"] == "0"
        assert result["days"][14]["confirmed"] == "-30"
        assert (
            result["baseline"]["closing_balance"]
            == result["scenario"]["closing_balance"]
            == "-30"
        )
        if scenario == sid:
            assert any("확인" in warning for warning in result["warnings"])
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        events, _ = cash_month_events(conn, sid, AS_OF, date(2026, 2, 28), {bank})
        (event,) = events
        assert event.source_key == f"commitment/{receipt['id']}"
        assert len(event.aliases) == 1 and event.aliases[0].startswith(kind + "/")
        assert conn.total_changes == 0


@pytest.mark.parametrize(
    "reorder,ambiguous", [(False, False), (True, False), (True, True)]
)
def test_changed_alias_account_holds_only_possible_replacements(
    client, reorder, ambiguous
):
    accounts = setup(client)
    bank = accounts["cash"]
    other, changed, equal = [
        account(client, name, "asset") for name in ("독립", "변경", "동액")
    ]
    sid = create(client)["id"]
    card_rule(client, accounts, start_date="2026-02-10")
    legs = [(bank, -30), (other, -4)]
    if ambiguous:
        legs.append((equal, -30))
    path, change = add_plan(
        client, sid, *legs, (accounts["card"], 64 if ambiguous else 34)
    )
    receipt = freeze(client, bank, "recurring_rule", day="2026-02-15")
    change["postings"][0]["account_id"] = changed
    if reorder:
        change["postings"].reverse()
    assert client.put(path, json=change).is_success
    original = (
        report(client, month="2026-02"),
        client.get(path.rsplit("/", 1)[0]).json(),
    )
    selected = [bank, other, changed, equal]
    result = read(client, selected, sid)
    assert result["baseline"]["closing_balance"] == "-30"
    assert result["scenario"]["closing_balance"] == "-34"
    assert result == read(client, selected, sid)
    independent = read(client, [other], sid)
    assert (
        independent["scenario"]["closing_balance"] == "-4"
        and not independent["warnings"]
    )
    for candidate in [changed, equal] if ambiguous else [changed]:
        held = read(client, [candidate], sid)
        assert held["scenario"]["closing_balance"] == "0"
        assert any("출금 계정" in message for message in held["warnings"])
    plan, confirmed = cash_events(client, sid, selected)
    assert plan.assumptions == -4 and confirmed.confirmed == -30
    assert confirmed.source_key == f"commitment/{receipt['id']}"
    assert len(confirmed.aliases) == 1 and confirmed.aliases[0].startswith(
        "recurring_rule/"
    )
    assert original == (
        report(client, month="2026-02"),
        client.get(path.rsplit("/", 1)[0]).json(),
    )


@pytest.mark.parametrize(
    "amount,confirmed", [(29, True), (30, True), (29, False), (30, False)]
)
@pytest.mark.parametrize("extra", [False, True])
def test_changed_alias_cannot_borrow_an_independent_credit(
    client, amount, confirmed, extra
):
    accounts = setup(client)
    bank = accounts["cash"]
    changed, other, small = [
        account(client, name, "asset") for name in ("변경", "독립", "소액")
    ]
    sid = create(client)["id"]
    card_rule(client, accounts, start_date="2026-02-10")
    credits = [(bank, -30), (other, -amount)]
    if extra:
        credits.append((small, -4))
    path, change = add_plan(
        client, sid, *credits, (accounts["card"], 30 + amount + 4 * extra)
    )
    freeze(client, bank, "recurring_rule", day="2026-02-15")
    if confirmed:
        freeze(client, other, "planned", amount, "2026-02-17")
    postings = change["postings"]
    postings[0].update(account_id=changed, amount=-31)
    postings[-1]["amount"] += 1
    if extra:
        postings.reverse()
    assert client.put(path, json=change).is_success
    held = read(client, [changed], sid)
    assert held["scenario"]["closing_balance"] == "0"
    assert held["warnings"] and not cash_events(client, sid, [changed])
    selected = [bank, changed, other]
    result = read(client, selected, sid)
    assert result["scenario"]["closing_balance"] == str(-30 - amount)
    assert result["scenario"]["first_shortage_date"] == (
        "2026-02-15" if confirmed else "2026-02-10"
    )
    assert result == read(client, selected, sid)
    independent = read(client, [other], sid)
    assert independent["scenario"]["closing_balance"] == str(-amount)
    assert not independent["warnings"]
    if extra:
        assert read(client, [small], sid)["scenario"]["closing_balance"] == "-4"
        assert not read(client, [small], sid)["warnings"]
    events = cash_events(client, sid, selected)
    assert [
        (event.date.day, event.confirmed, event.assumptions) for event in events
    ] == (
        [(15, -30, 0), (17, -amount, 0)]
        if confirmed
        else [(10, 0, -amount), (15, -30, 0)]
    )


def test_changed_alias_holds_only_its_own_funding_leg(client):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "저축", "asset")
    sid = create(client)["id"]
    card_rule(client, accounts, start_date="2026-02-10")
    path, change = add_plan(
        client, sid, (bank, -30), (other, -4), (accounts["card"], 34)
    )
    freeze(client, bank, "recurring_rule", day="2026-02-15")
    change["postings"][0]["amount"], change["postings"][2]["amount"] = -31, 35
    assert client.put(path, json=change).is_success
    result = read(client, [bank, other], sid)
    assert result["baseline"]["closing_balance"] == "-30"
    assert result["scenario"]["closing_balance"] == "-34"
    assert result["warnings"]
    assert not read(client, [other], sid)["warnings"]


def test_confirmed_aliases_move_only_the_selected_occurrence(client):
    accounts = setup(client)
    bank = accounts["cash"]
    card_rule(client, accounts)
    purchase(
        client,
        accounts,
        date="2026-01-01",
        months=2,
        principal=60,
        first_due_date="2026-01-10",
    )
    (group,) = report(client)["candidates"]
    assert {item["kind"] for item in group["options"]} == {
        "recurring_rule",
        "installment",
    }
    receipt = confirm(client, group)
    save(client, schedule(**receipt, account_id=bank, settlement_date="2026-01-15"))
    january = read(client, [bank], month="2026-01", as_of_date="2026-01-02")
    assert january["days"][9]["balance"] == "0"
    assert january["baseline"]["closing_balance"] == "-30"
    assert read(client, [bank])["baseline"]["closing_balance"] == "-30"


def test_confirmed_split_plan_preserves_other_leg_and_internal_transfer(client):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "저축", "asset")
    sid = create(client)["id"]
    post(
        client, sid, "2026-02-03", [(bank, -7), (other, -4), (accounts["expense"], 11)]
    )
    card_rule(
        client,
        {"cash": bank, "card": other},
        7,
        start_date="2026-02-05",
        schedule="monthly:5",
    )
    for group in report(client, month="2026-02")["candidates"]:
        option = group["options"][0]
        if option["account_id"] == bank:
            receipt = save(
                client,
                dict(
                    request_id=str(uuid4()),
                    version=0,
                    month="2026-02",
                    token=group["token"],
                    source_key=option["key"],
                ),
            )
            save(
                client,
                schedule(
                    **receipt, account_id=bank, amount="7", settlement_date="2026-02-07"
                ),
            )
    result = read(client, [bank, other], sid)
    assert result["days"][2]["balance"] == "-4"
    assert result["scenario"]["closing_balance"] == "-11"
    assert result["baseline"]["closing_balance"] == "-7"
    assert read(client, [other], sid)["baseline"]["closing_balance"] == "7"


def test_confirmed_generated_transfer_preserves_split_destinations(client):
    bank, savings, cash = [
        account(client, name, "asset") for name in ("은행", "저축", "현금")
    ]
    card_rule(client, {"cash": bank, "card": savings}, 7, start_date="2026-02-10")
    (generated,) = client.post("/api/materialize").json()["transactions"]
    original = detail(client, generated["id"])
    change = edit_body(original)
    next(leg for leg in change["postings"] if leg["amount"] > 0)["amount"] = 4
    change["postings"].append(dict(account_id=cash, amount=3))
    assert put(client, original, change).is_success
    freeze(client, bank, "recurring_rule", 7, "2026-02-15")
    for selected, expected in [
        ([bank, savings, cash], "0"),
        ([bank, savings], "-3"),
        ([savings], "4"),
        ([cash], "3"),
        ([bank], "-7"),
    ]:
        result = read(client, selected)
        assert result["days"][9]["balance"] == "0"
        assert result["days"][14]["confirmed"] == expected
        assert (
            result["baseline"]["closing_balance"]
            == result["scenario"]["closing_balance"]
            == expected
        )
        assert not result["warnings"]
        posted = read(client, selected, as_of_date="2026-02-10")
        assert posted["days"][14]["confirmed"] == "0" and not posted["warnings"]
        assert posted["baseline"]["closing_balance"] == expected


@pytest.mark.parametrize("posted", [False, True])
def test_deleted_rule_requires_direction_or_linked_occurrence(client, posted):
    bank, savings = [account(client, name, "asset") for name in ("은행", "저축")]
    card_rule(client, {"cash": bank, "card": savings}, 7, start_date="2026-02-10")
    (rule,) = client.get("/api/rules").json()
    freeze(client, bank, "recurring_rule", 7, "2026-02-15")
    if posted:
        assert client.post("/api/materialize").json()["created"] == 1
    assert client.delete(f"/api/rules/{rule['id']}").is_success
    result = read(client, [bank, savings])
    assert result["baseline"]["closing_balance"] == "0"
    if posted:
        assert read(client, [savings])["baseline"]["closing_balance"] == "7"
        assert not result["warnings"]
    else:
        assert any("확인" in warning for warning in result["warnings"])
        assert read(client, [bank])["baseline"]["closing_balance"] == "0"


@pytest.mark.parametrize("edit", ["destination", "amount", "order"])
def test_confirmed_split_requires_original_destinations_and_shares(client, edit):
    bank, first, second, other = [
        account(client, name, "asset") for name in ("은행", "가", "나", "다")
    ]
    sid = create(client)["id"]
    path, change = add_plan(client, sid, (bank, -7), (first, 4), (second, 3))
    freeze(client, bank, "planned", 7, "2026-02-15")
    save(
        client,
        schedule(
            account_id=other,
            amount="3",
            due_date="2026-02-16",
            settlement_date="2026-02-16",
        ),
    )
    postings = change["postings"]
    if edit == "destination":
        postings[1]["account_id"] = other
    elif edit == "amount":
        postings[1]["amount"], postings[2]["amount"] = 3, 4
    else:
        postings.reverse()
    assert client.put(path, json=change).is_success
    for scenario in [1, sid]:
        result = read(client, [other], scenario)
        assert result["baseline"] == result["scenario"]
        assert result["scenario"]["closing_balance"] == "-3"
        assert result["scenario"]["first_shortage_date"] == "2026-02-16"
        assert bool(result["warnings"]) == (edit == "destination")
        assert [
            event.confirmed for event in cash_events(client, scenario, [other])
        ] == [-3]
        original = read(client, [first], scenario)
        assert original["scenario"]["closing_balance"] == (
            "4" if edit == "order" else "0"
        )
        assert bool(original["warnings"]) == (edit != "order")
        assert not cash_events(client, scenario, [bank, first, second])
        assert result == read(client, [other], scenario)


def test_split_destinations_move_with_their_single_credit(client):
    bank, savings, cash = [
        account(client, name, "asset") for name in ("은행", "저축", "현금")
    ]
    sid = create(client)["id"]
    post(client, sid, "2026-02-10", [(bank, -7), (savings, 4), (cash, 3)])
    freeze(client, bank, "planned", 7, "2026-02-15")
    both = read(client, [bank, savings, cash], sid)
    assert all(day["balance"] == day["baseline_balance"] == "0" for day in both["days"])
    partial = read(client, [bank, savings], sid)
    assert partial["days"][9]["balance"] == "0"
    assert partial["days"][14]["balance"] == "-3"
    assert read(client, [cash])["baseline"]["closing_balance"] == "3"


def test_ambiguous_many_to_many_is_held(client):
    bank, savings, cash = [
        account(client, name, "asset") for name in ("은행", "저축", "현금")
    ]
    expense = account(client, "비용", "expense")
    sid = create(client)["id"]
    post(
        client, sid, "2026-02-10", [(bank, -7), (cash, -2), (savings, 4), (expense, 5)]
    )
    freeze(client, bank, "planned", 7)
    data = read(client, [bank, savings], sid)
    assert (
        data["baseline"]["closing_balance"]
        == data["scenario"]["closing_balance"]
        == "0"
    )
    assert any("분개" in warning for warning in data["warnings"])


def test_reordered_plan_matches_duplicate_only_on_unconfirmed_leg(client):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "저축", "asset")
    sid = create(client)["id"]
    card_rule(
        client, {"cash": other, "card": accounts["expense"]}, 4, start_date="2026-02-10"
    )
    path, change = add_plan(
        client, sid, (bank, -7), (other, -4), (accounts["expense"], 11)
    )
    freeze(client, bank, "planned", 7, "2026-02-15")
    for reordered in (False, True):
        if reordered:
            postings = change["postings"]
            postings[0], postings[1] = postings[1], postings[0]
            assert client.put(path, json=change).is_success
        for selected, expected in [
            ([bank, other], "-11"),
            ([other], "-4"),
            ([bank], "-7"),
        ]:
            result = read(client, selected, sid)
            assert result["scenario"]["closing_balance"] == expected
            assert sum("중복" in warning for warning in result["warnings"]) == int(
                other in selected
            )


def test_confirmed_plan_identified_by_funding_account_after_reordering(client):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "저축", "asset")
    sid = create(client)["id"]
    path = f"/api/scenarios/{sid}/planned-transactions"
    postings = [
        dict(account_id=bank, amount=-7),
        dict(account_id=other, amount=-4),
        dict(account_id=accounts["expense"], amount=11),
    ]
    body = dict(
        date="2026-02-10", description="예정", scenario_version=1, postings=postings
    )
    txn = client.post(path, json=body).json()["transaction"]["id"]
    freeze(client, bank, "planned", 7)
    postings[0], postings[1] = postings[1], postings[0]
    assert client.put(f"{path}/{txn}", json=body | dict(scenario_version=2)).is_success
    assert read(client, [bank, other], sid)["scenario"]["closing_balance"] == "-11"
    assert read(client, [other], sid)["scenario"]["closing_balance"] == "-4"
    postings[1]["amount"], postings[2]["amount"] = -8, 12
    assert client.put(f"{path}/{txn}", json=body | dict(scenario_version=3)).is_success
    assert read(client, [bank], sid)["warnings"]


@pytest.mark.parametrize("kind", ["planned", "recurring_rule"])
def test_deleted_selected_plan_is_not_replaced_by_rule_alias(client, kind):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    card_rule(client, accounts, start_date="2026-02-10")
    path, _ = add_plan(client, sid, (bank, -30), (accounts["card"], 30))
    freeze(client, bank, kind, day="2026-02-15")
    assert client.delete(path, headers={"If-Match": f'"scenario-{sid}-v2"'}).is_success
    for scenario in [1, sid]:
        result = read(client, [bank], scenario)
        assert result["scenario"]["closing_balance"] == (
            "0" if kind == "planned" else "-30"
        )
        assert bool(result["warnings"]) == (kind == "planned")


@pytest.mark.parametrize("edit", ["schedule_only", "plan_first", "schedule_first"])
def test_selected_plan_not_rule_controls_group_identity(client, edit):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    card_rule(client, accounts, start_date="2026-02-10")
    path, change = add_plan(client, sid, (bank, -30), (accounts["card"], 30))
    receipt = freeze(client, bank, "planned", day="2026-02-15")
    change["postings"][0]["amount"], change["postings"][1]["amount"] = -31, 31
    if edit == "plan_first":
        assert client.put(path, json=change).is_success
    receipt = save(
        client,
        schedule(
            **receipt,
            account_id=bank,
            amount="31",
            due_date="2026-02-10",
            settlement_date="2026-02-15",
        ),
    )
    if edit == "schedule_first":
        assert client.put(path, json=change).is_success
    for day, payment, remaining in [(2, 0, 31), (3, 10, 21), (4, 21, 0)]:
        if payment:
            txn = transaction(
                client, accounts["card"], bank, payment, date=f"2026-02-0{day}"
            )
            receipt = link_cash(client, receipt, txn, payment)
        expected = remaining if edit == "schedule_only" else 0
        assert report(client, month="2026-02")["cash"] == (
            {"2026-02-15": str(remaining)} if remaining else {}
        )
        result = read(client, [bank], sid, as_of_date=f"2026-02-0{day}")
        assert result["baseline"] == result["scenario"]
        assert result["scenario"]["closing_balance"] == str(remaining - 31 - expected)
        assert bool(result["warnings"]) == (edit != "schedule_only")
        events = cash_events(client, sid, [bank], day)
        assert [event.confirmed for event in events] == (
            [-expected] if expected else []
        )
        if expected:
            assert len(events[0].aliases) == 2 and events[0].date.day == 15
        assert result == read(client, [bank], sid, as_of_date=f"2026-02-0{day}")


def test_confirmed_amount_edit_keeps_original_plan_identity(client):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    path, _ = add_plan(client, sid, (bank, -30), (accounts["expense"], 30))
    receipt = freeze(client, bank, "planned", day="2026-02-15")
    receipt = save(
        client,
        schedule(
            **receipt,
            account_id=bank,
            amount="31",
            due_date="2026-02-10",
            settlement_date="2026-02-15",
        ),
    )

    def snapshot():
        return (
            report(client, month="2026-02"),
            client.get(path.rsplit("/", 1)[0]).json(),
            client.get("/api/transactions").json(),
        )

    for day, payment, remaining in [(2, 0, 31), (3, 10, 21), (4, 21, 0)]:
        if payment:
            txn = transaction(
                client, accounts["expense"], bank, payment, date=f"2026-02-0{day}"
            )
            receipt = link_cash(client, receipt, txn, payment)
        before = snapshot()
        assert before[0]["cash"] == (
            {"2026-02-15": str(remaining)} if remaining else {}
        )
        result = read(client, [bank], sid, as_of_date=f"2026-02-0{day}")
        assert result["days"][14]["confirmed"] == str(-remaining)
        assert not result["warnings"]
        assert result["baseline"] == result["scenario"]
        assert result["scenario"]["closing_balance"] == "-31"
        assert result == read(client, [bank], sid, as_of_date=f"2026-02-0{day}")
        events = cash_events(client, sid, [bank], day)
        assert [event.confirmed for event in events] == (
            [-remaining] if remaining else []
        )
        if remaining:
            assert events[0].aliases == (f"planned/{path.split('/')[-1]}/1",)
        assert snapshot() == before
    assert cash_events(client, sid, [bank], 2)[0].confirmed == -31


@pytest.mark.parametrize("changed", [31, 32])
def test_original_plan_edit_cannot_masquerade_as_confirmed_amount(client, changed):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    path, change = add_plan(client, sid, (bank, -30), (accounts["expense"], 30))
    receipt = freeze(client, bank, "planned", day="2026-02-15")
    save(
        client,
        schedule(
            **receipt,
            account_id=bank,
            amount="31",
            due_date="2026-02-10",
            settlement_date="2026-02-15",
        ),
    )
    change["postings"][0]["amount"], change["postings"][1]["amount"] = -changed, changed
    assert client.put(path, json=change).is_success
    result = read(client, [bank], sid)
    assert result["scenario"]["closing_balance"] == "0"
    assert any("원본" in warning for warning in result["warnings"])
    assert not cash_events(client, sid, [bank])


def test_settlement_clock_and_exact_amounts(client):
    accounts = setup(client)
    bank = accounts["cash"]
    today = save(client, schedule(account_id=bank, settlement_date="2026-02-02"))
    tid = transaction(client, accounts["card"], bank, 20, date="2026-02-02")
    (posting,) = report(client, transaction_id=tid)["postings"]
    save(
        client,
        dict(
            **today,
            request_id=str(uuid4()),
            stage="settlement",
            transaction_id=tid,
            transaction_version=posting["transaction_version"],
            posting_id=posting["posting_id"],
            allocated_amount="20",
        ),
    )
    save(client, schedule(account_id=bank, settlement_date="2026-01-31"))
    save(client, schedule(account_id=bank))
    for _ in range(2):
        save(
            client,
            schedule(
                account_id=bank, amount=str(2**63 - 1), settlement_date="2026-02-03"
            ),
        )
    result = read(client, [bank])
    first, second, third = result["days"][:3]
    assert first["balance"] == "0"
    assert second["actual_close"] == "-20" and second["today_unsettled"] == "-10"
    assert second["balance"] == "-30"
    assert third["confirmed"] == "-18446744073709551614"
    assert result["baseline"]["closing_balance"] == "-18446744073709551644"
    assert [row["amount"] for row in result["overdue_unsettled"]] == ["30"]
    assert [row["amount"] for row in result["unscheduled_settlement"]] == ["30"]


def test_choose_live_won_asset_leaves_or_show_no_balances(client):
    bank = account(client, "은행", "asset")
    archived = account(client, "보관", "asset")
    assert client.post(f"/api/accounts/{archived}/archive").is_success
    group = client.post(
        "/api/accounts", json=dict(name="그룹", type="asset", is_placeholder=True)
    ).json()["id"]
    with closing(connect(client.app.state.db_path)) as conn:
        usd = conn.execute(
            "INSERT INTO accounts(name,type,currency,position) VALUES ('외화','asset','USD',10)"
        ).lastrowid
        conn.commit()
    empty = read(client, [])
    assert empty["accounts"] == [{"id": bank, "name": "은행", "path": "은행"}]
    assert empty["days"] == [] and empty["opening_balance"] is None
    assert empty["baseline"] is empty["scenario"] is None
    for invalid in (
        usd,
        archived,
        group,
        999999,
        2**64,
        test_api.opening_account_id(client),
        *(account(client, kind, kind) for kind in ("expense", "liability", "income")),
    ):
        response = client.get(
            "/api/scenarios/1/cash-month",
            params=dict(
                month="2026-02", as_of_date="2026-02-02", account_ids=[bank, invalid]
            ),
        )
        assert response.status_code in (400, 422), response.text


def test_daily_closes_and_shortage():
    report = cash_month(
        date(2026, 2, 1),
        AS_OF,
        10,
        actual={2: -4},
        events=[
            CashEvent(date(2026, 2, 3), "지출", forecast=-8),
            CashEvent(date(2026, 2, 4), "입금", forecast=5),
        ],
    )
    assert [day["balance"] for day in report["days"][1:4]] == ["6", "-2", "3"]
    assert len(report["days"]) == 28
    assert (
        report["baseline"]
        == report["scenario"]
        == {
            "closing_balance": "3",
            "first_shortage_date": "2026-02-03",
            "maximum_shortage": "2",
        }
    )


def read(client, ids, sid=1, **changes):
    params = dict(month="2026-02", as_of_date=AS_OF.isoformat(), account_ids=ids)
    response = client.get(f"/api/scenarios/{sid}/cash-month", params=params | changes)
    assert response.status_code == 200, response.text
    return response.json()


def test_future_month_starts_at_each_projected_close(client):
    accounts = setup(client)
    bank = accounts["cash"]
    income = account(client, "급여", "income")
    sid = create(client)["id"]
    post(client, 1, "2026-02-01", [(income, -10), (bank, 10)])
    save(client, schedule(account_id=bank, amount="3", settlement_date="2026-02-10"))
    post(client, 1, "2026-02-28", [(bank, -99), (accounts["expense"], 99)])
    post(client, sid, "2026-02-02", [(bank, -2), (accounts["expense"], 2)])
    feb = read(client, [bank], sid)
    march = read(client, [bank], sid, month="2026-03")
    assert march["opening_balance"] == feb["baseline"]["closing_balance"] == "7"
    assert (
        march["scenario_opening_balance"] == feb["scenario"]["closing_balance"] == "5"
    )
    assert march["days"][0]["balance"] == "5"


def test_actual_baseline_and_nested_assumptions_are_read_only(client):
    bank = account(client, "통장", "asset")
    savings = account(client, "저축", "asset")
    expense = account(client, "지출", "expense")
    income = account(client, "급여", "income")
    post(client, 1, "2026-01-31", [(income, -10), (bank, 10)])
    post(client, 1, "2026-02-01", [(bank, -7), (savings, 7)])
    post(client, 1, "2026-02-02", [(bank, -4), (expense, 4)])
    post(client, 1, "2026-02-03", [(bank, -99), (expense, 99)])
    for day, source, target, amount in [
        (3, bank, expense, 8),
        (4, income, bank, 5),
        (5, savings, bank, 7),
    ]:
        card_rule(
            client, {"cash": source, "card": target}, amount, schedule=f"monthly:{day}"
        )
    parent = create(client)["id"]
    post(client, parent, "2026-02-03", [(income, -2), (bank, 2)])
    child = client.post(
        "/api/scenarios",
        json=dict(name="대안", fork_date="2026-02-02", base_scenario_id=parent),
    ).json()["scenario"]["id"]
    post(client, child, "2026-02-06", [(bank, -6), (expense, 6)])
    before = [
        client.get(path).json()
        for path in (
            "/api/transactions",
            f"/api/scenarios/{child}/planned-transactions",
        )
    ]
    report = read(client, [bank, savings], child)
    assert report == read(client, [bank, savings], child)
    assert report["opening_balance"] == "10"
    root = read(client, [bank, savings], parent)
    assert [day["baseline_balance"] for day in root["days"][:5]] == [
        "10",
        "6",
        "-2",
        "3",
        "3",
    ]
    assert root["baseline"]["first_shortage_date"] == "2026-02-03"
    assert root["baseline"]["closing_balance"] == "3"
    assert report["baseline"] == root["scenario"]
    assert report["baseline_name"] == "계획"
    assert report["baseline"]["closing_balance"] == "5"
    assert report["scenario"]["first_shortage_date"] == "2026-02-06"
    assert report["scenario"]["maximum_shortage"] == "1"
    assert read(client, [bank], parent)["days"][0]["balance"] == "3"
    assert read(client, [savings])["scenario"]["first_shortage_date"] is None
    assert [
        client.get(path).json()
        for path in (
            "/api/transactions",
            f"/api/scenarios/{child}/planned-transactions",
        )
    ] == before
