"""One withdrawal may have several proofs, but cannot pay two unrelated bills."""

from uuid import uuid4

import pytest
import test_api
from test_cash_month import freeze, read
from test_commitments import card_rule, report, save, schedule
from test_installments import allocate, plans, purchase, setup, transaction

client = test_api.client


def manual(client, bank):
    return save(
        client,
        schedule(account_id=bank, due_date="2026-02-14", settlement_date="2026-02-14"),
    )


def claim(client, receipt, txn, amount, stage="settlement", status=200):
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
        status,
    )


@pytest.mark.parametrize("stage", ["payment", "settlement"])
def test_one_automatic_withdrawal_cannot_cover_another_bill(client, stage):
    accounts = setup(client)
    bank = accounts["cash"]
    card_rule(client, accounts, start_date="2026-02-10")
    recurring = freeze(client, bank, "recurring_rule")
    other = manual(client, bank)
    (txn,) = client.post("/api/materialize").json()["transactions"]
    claim(client, other, txn["id"], 1, stage, 409)
    claim(client, recurring, txn["id"], 30, stage)
    result = read(client, [bank], as_of_date="2026-02-10")
    assert result["baseline"]["closing_balance"] == "-60"
    assert [item["id"] for item in result["scheduled"]] == [other["id"]]


def test_confirmation_cannot_claim_a_withdrawal_already_linked_to_another_bill(client):
    accounts = setup(client)
    bank = accounts["cash"]
    card_rule(client, accounts, start_date="2026-02-10")
    (txn,) = client.post("/api/materialize").json()["transactions"]
    claim(client, manual(client, bank), txn["id"], 30)
    (group,) = report(client, month="2026-02")["candidates"]
    (option,) = group["options"]
    save(
        client,
        dict(
            request_id=str(uuid4()),
            version=0,
            month="2026-02",
            token=group["token"],
            source_key=option["key"],
        ),
        409,
    )
    assert len(report(client, month="2026-02")["rows"]) == 1


@pytest.mark.parametrize("first", ["installment", "explicit", "confirmation"])
def test_installment_and_explicit_links_share_cash_capacity(client, first):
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
    item = plans(client)[0]["installments"][0]["id"]
    if first != "confirmation":
        bill = freeze(client, bank, "installment")
    other = manual(client, bank)
    txn = transaction(client, accounts["card"], bank, 20, date="2026-02-02")
    if first == "explicit":
        claim(client, other, txn, 11)
        assert allocate(client, txn, [(item, 10)]).status_code == 409
        assert allocate(client, txn, [(item, 9)]).is_success
        return
    assert allocate(client, txn, [(item, 10)]).is_success
    if first == "confirmation":
        claim(client, other, txn, 11)
        (group,) = report(client, month="2026-02")["candidates"]
        save(
            client,
            dict(
                request_id=str(uuid4()),
                version=0,
                month="2026-02",
                token=group["token"],
                source_key=group["options"][0]["key"],
            ),
            409,
        )
        return
    claim(client, other, txn, 11, status=409)
    claim(client, other, txn, 10)
    claim(client, bill, txn, 10)
    assert read(client, [bank])["baseline"]["closing_balance"] == "-60"


def test_edit_cannot_take_back_cash_already_assigned_to_a_second_bill(client):
    accounts = setup(client)
    bank = accounts["cash"]
    card_rule(client, accounts, start_date="2026-02-10")
    recurring = freeze(client, bank, "recurring_rule", amount=20)
    (txn,) = client.post("/api/materialize").json()["transactions"]
    claim(client, manual(client, bank), txn["id"], 10)
    save(
        client,
        schedule(
            **recurring,
            account_id=bank,
            amount="21",
            due_date="2026-02-10",
            settlement_date="2026-02-10",
        ),
        409,
    )
    assert (
        read(client, [bank], as_of_date="2026-02-10")["baseline"]["closing_balance"]
        == "-50"
    )
