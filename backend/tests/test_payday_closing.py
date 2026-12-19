"""Issue 37. One split repayment across five actual-ledger reports."""

from uuid import uuid4

import test_allocations as budget
import test_cash_month as cash
import test_commitments as bills
import test_loans as loans
import test_salaries as salaries
import test_api
from test_api import make_account
from test_transaction_edit import detail

client = test_api.client


def test_salary_and_single_repayment_survive_repeated_month_close(client):
    bank = make_account(client, "입출금", "asset")
    wage = make_account(client, "기본급", "income")
    debt = make_account(client, "대출", "liability")
    cost = make_account(client, "이자", "expense")
    pay = budget.transfer(client, bank, wage, 100)
    response = client.post(
        "/api/transactions",
        json=dict(
            date="2026-01-05",
            description="원리금",
            postings=[
                dict(account_id=debt, amount=8),
                dict(account_id=cost, amount=2),
                dict(account_id=bank, amount=-10),
            ],
        ),
    )
    assert response.status_code == 201
    tx = detail(client, response.json()["id"])

    def ledger():
        return [
            client.get("/api/" + path).json()
            for path in ("transactions", "balances", "scenarios")
        ]

    before = ledger()
    salaries.save(client, salaries.statement(pay))
    bill = bills.save(
        client,
        bills.schedule(
            title="원리금",
            account_id=bank,
            amount="10",
            settlement_date="2026-01-20",
        ),
    )
    budget.save(
        client, budget.target("debt_principal", debt, commitment_ids=[bill["id"]])
    )
    loan = loans.save(client, loans.command(debt, opening_principal="80"))
    for account, amount, kind in [
        (debt, 8, "regular_principal"),
        (cost, 2, "interest"),
    ]:
        loan = loans.change(
            client, loan, "allocate", **loans.link(tx, account, amount, kind)
        )
    for stage in ("payment", "settlement"):
        command = dict(
            **bill,
            stage=stage,
            request_id=str(uuid4()),
            transaction_id=tx["id"],
            transaction_version=tx["version"],
            allocated_amount="10",
            posting_id=next(
                p["posting_id"] for p in tx["postings"] if p["account_id"] == bank
            ),
        )
        bill = bills.save(client, command)
        assert bills.save(client, command) == bill

    for _ in range(2):
        month = budget.report(client)
        assert month["salary"] == "100"
        assert month["rows"]["spending"]["actual"] == "2"
        assert month["rows"]["debt_principal"]["actual"] == "8"
        assert month["unallocated"] == "90"
        contract = loans.report(client)["loans"][0]
        assert (contract["closing_principal"], contract["interest"]) == ("72", "2")
        result = cash.read(client, [bank], month="2026-01", as_of_date="2026-01-11")
        assert result["baseline"]["closing_balance"] == "90"
        day = result["days"][19]
        assert day["confirmed"] == day["forecast"] == "0"
        assert ledger() == before


def test_one_bank_posting_cannot_fund_unrelated_bills_twice(client):
    bank = make_account(client, "은행", "asset")
    expense = make_account(client, "비용", "expense")
    tx = budget.transfer(client, expense, bank, 10)
    first, other = [
        bills.save(client, bills.schedule(account_id=bank)) for _ in range(2)
    ]

    def allocate(receipt, amount, stage, status=200):
        return bills.save(
            client,
            dict(
                **receipt,
                stage=stage,
                request_id=str(uuid4()),
                transaction_id=tx["id"],
                transaction_version=tx["version"],
                posting_id=tx["postings"][1]["posting_id"],
                allocated_amount=str(amount),
            ),
            status,
        )

    first = allocate(first, 6, "settlement")
    first = allocate(first, 4, "payment")
    allocate(other, 5, "payment", 409)
    other = allocate(other, 4, "payment")
    allocate(first, 2, "payment")
    allocate(other, 5, "settlement", 409)
    allocate(other, 4, "settlement")
