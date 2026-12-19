import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, replace

from moneymap.app_services.scenarios import now
from moneymap.domain.allocation import (
    PURPOSES,
    Target,
    average,
    measures,
    recent_months,
)
from moneymap.domain.commitment import stage_totals
from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.installments import row_balances
from moneymap.domain.scenario import ACTUAL_SCENARIO_ID

from .commitments import confirmed_schedules
from .common import _account_write
from .installments import statement_costs
from .krw_reporting import KRW_TRANSACTION
from .salaries import salary_report

ACCOUNT_TYPES = dict(savings="asset", investment="asset", debt_principal="liability")
ELIGIBLE = """
 SELECT a.id,a.name,a.type,a.archived FROM accounts a
 WHERE a.currency='KRW' AND a.is_system=0 AND a.is_placeholder=0
 AND a.type IN ('asset','liability')
 AND NOT EXISTS(SELECT 1 FROM accounts child WHERE child.parent_id=a.id)
"""


def save_target(conn, command: Target):
    key = str(command.request_id)
    digest = hashlib.sha256(command.model_dump_json().encode()).hexdigest()
    with _account_write(conn):
        receipt = conn.execute(
            "SELECT * FROM allocation_requests WHERE request_id=?", (key,)
        ).fetchone()
        if receipt:
            if receipt["payload_hash"] != digest:
                raise DomainConflictError("다른 배분 목표에 사용한 요청 번호입니다")
            return dict(id=receipt["target_id"], version=receipt["result_version"])
        row = conn.execute(
            "SELECT id,version FROM allocation_targets WHERE month=? AND purpose=?",
            (command.month, command.purpose),
        ).fetchone()
        if command.version != (row["version"] if row else 0):
            raise DomainConflictError("목표가 바뀌었습니다. 최신 내용을 확인하세요")
        for account in command.account_ids:
            valid = conn.execute(
                ELIGIBLE
                + """
             AND a.type=? AND a.id=? AND (a.archived=0 OR EXISTS (
                SELECT 1 FROM allocation_accounts WHERE target_id=? AND account_id=a.id))
             """,
                (
                    ACCOUNT_TYPES.get(command.purpose),
                    account,
                    row["id"] if row else None,
                ),
            ).fetchone()
            if not valid:
                raise DomainValidationError(
                    "목적에 맞는 활성 원화 말단 계정을 선택하세요"
                )
        for plan in command.commitment_ids:
            if not conn.execute(
                "SELECT 1 FROM commitments WHERE id=? AND substr(due_date,1,7)=?",
                (plan, command.month),
            ).fetchone():
                raise DomainValidationError("해당 월의 일정을 선택하세요")
        target_id, version = conn.execute(
            """
          INSERT INTO allocation_targets(month,purpose,target_amount,target_ratio,version)
          VALUES(?,?,?,?,1) ON CONFLICT(month,purpose) DO UPDATE SET
          target_amount=excluded.target_amount,target_ratio=excluded.target_ratio,version=version+1
          RETURNING id,version
        """,
            (
                command.month,
                command.purpose,
                command.target_amount,
                command.target_ratio,
            ),
        ).fetchone()
        conn.execute("DELETE FROM allocation_accounts WHERE target_id=?", (target_id,))
        conn.execute("DELETE FROM allocation_plans WHERE target_id=?", (target_id,))
        conn.executemany(
            "INSERT INTO allocation_accounts VALUES(?,?)",
            [(target_id, i) for i in command.account_ids],
        )
        conn.executemany(
            "INSERT INTO allocation_plans VALUES(?,?)",
            [(target_id, i) for i in command.commitment_ids],
        )
        conn.execute(
            "INSERT INTO allocation_requests VALUES(?,?,?,?)",
            (key, digest, target_id, version),
        )
        return dict(id=target_id, version=version)


def targets(conn, month):
    rows = {
        p: dict(
            version=0,
            target_amount=None,
            target_ratio=None,
            account_ids=[],
            commitment_ids=[],
        )
        for p in PURPOSES
    }
    for t in conn.execute("SELECT * FROM allocation_targets WHERE month=?", (month,)):
        amount = t["target_amount"]
        rows[t["purpose"]].update(
            version=t["version"],
            target_amount=str(amount) if amount is not None else None,
            target_ratio=t["target_ratio"],
            account_ids=[
                r[0]
                for r in conn.execute(
                    "SELECT account_id FROM allocation_accounts WHERE target_id=?",
                    (t["id"],),
                )
            ],
            commitment_ids=[
                r[0]
                for r in conn.execute(
                    """SELECT c.id FROM allocation_plans l JOIN commitments c
                ON c.id=l.commitment_id WHERE l.target_id=? AND substr(c.due_date,1,7)=?""",
                    (t["id"], month),
                )
            ],
        )
    return rows


REPORTABLE = f"""
    t.scenario_id={ACTUAL_SCENARIO_ID} AND t.posted=1 AND {KRW_TRANSACTION}
    AND NOT EXISTS(SELECT 1 FROM postings x JOIN accounts b ON x.account_id=b.id
                   WHERE x.txn_id=t.id AND b.is_system=1)
    AND NOT EXISTS(SELECT 1 FROM fx_trades WHERE t.id=krw_txn OR t.id=native_txn OR t.id=legacy_txn)
"""


def ledger(conn, start, month):
    return conn.execute(
        f"""
        SELECT substr(t.date,1,7) AS month,t.id,p.account_id,p.amount,a.type,a.name
        FROM transactions t JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
        WHERE t.date BETWEEN ? AND ? AND {REPORTABLE}
    """,
        (start + "-01", month + "-31"),
    )


def owners(rows):
    result = defaultdict(list)
    for purpose, row in rows.items():
        for account in row["account_ids"]:
            result[account].append(purpose)
    return result


def monthly_actuals(rows, net, spending):
    mapped = owners(rows)
    for purpose, row in rows.items():
        ids = row["account_ids"]
        row["duplicates"] = [i for i in ids if len(mapped[i]) > 1]
        row["status"] = (
            "pending_duplicate"
            if row["duplicates"]
            else "confirmed"
            if row["version"]
            else "unset"
        )
        row["net"] = {i: str(net[i]) for i in ids if len(mapped[i]) == 1}
        row["actual"] = (
            spending if purpose == "spending" else sum(map(int, row["net"].values()))
        )


def source_details(conn, month):
    destinations = defaultdict(set)
    expenses = set()
    for source in conn.execute(
        """
        SELECT s.commitment_id,s.to_account_id,a.type
        FROM (SELECT commitment_id,to_account_id FROM commitment_sources UNION
              SELECT commitment_id,to_account_id FROM allocation_occurrences) s
        JOIN accounts a ON a.id=s.to_account_id
        JOIN commitments c ON c.id=s.commitment_id WHERE substr(c.due_date,1,7)=?
    """,
        (month,),
    ):
        destinations[source["commitment_id"]].add(source["to_account_id"])
        if source["type"] == "expense":
            expenses.add(source["commitment_id"])
    return destinations, expenses


# A payment may be posted in a different month from the bill. Include those
# bills when calculating principal for the requested ledger period.
PAYMENT_SCOPE = """(substr(c.due_date,1,7)=:month OR c.id IN (
    SELECT link.commitment_id FROM (
        SELECT commitment_id,transaction_id FROM allocation_occurrences
        UNION ALL
        SELECT commitment_id,transaction_id FROM commitment_allocations
    ) link JOIN transactions tx ON tx.id=link.transaction_id
    JOIN commitment_sources src ON src.commitment_id=link.commitment_id
    WHERE tx.date BETWEEN :start AND :end AND src.installment_id IS NOT NULL
))"""


@dataclass(frozen=True)
class Bill:
    bill_month: str
    card: int
    principal: int
    booked: int
    costs: dict[int, int]

    @property
    def unbooked(self):
        return sum(self.costs.values())

    def after_payment(self, amount, debits):
        """Direct expenses pay their own component. A partial card debit
        with both principal and prebooked costs needs an explicit split."""
        # The schedule can claim only part of a larger interest or fee
        # posting. The ledger still records the whole expense.
        if len(debits) == 1:
            account, posted = next(iter(debits.items()))
            if account in self.costs and amount <= posted:
                debits = Counter({account: amount})
        on_card = debits[self.card]
        remaining = {
            account: due - debits[account] for account, due in self.costs.items()
        }
        direct = self.unbooked - sum(remaining.values())
        if amount != on_card + direct or any(value < 0 for value in remaining.values()):
            return None
        if on_card > self.principal + self.booked:
            return None
        if (
            self.booked
            and self.principal
            and 0 < on_card < self.principal + self.booked
        ):
            return None
        return replace(
            self,
            principal=max(0, self.principal - on_card),
            booked=self.booked - max(0, on_card - self.principal),
            costs=remaining,
        )


def occurrence_postings(conn, scope=None):
    legs = defaultdict(list)
    for leg in conn.execute(
        f"""
        SELECT c.id AS plan,t.id AS txn,o.to_account_id,d.type AS destination_type,
               p.account_id,p.id,p.amount,a.type,t.date,c.due_date,c.account_id AS funding,
               c.amount AS confirmed_amount FROM allocation_occurrences o
        JOIN commitments c ON c.id=o.commitment_id
        JOIN transactions t ON t.id=o.transaction_id
        JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
        LEFT JOIN accounts d ON d.id=o.to_account_id
        WHERE {PAYMENT_SCOPE if scope is not None else "1"} AND {REPORTABLE}
    """,
        scope or {},
    ):
        legs[leg["plan"], leg["txn"]].append(leg)
    return legs


def matches_destination(plan, postings, mapped, rows):
    """Check the frozen destination before using any leg of an occurrence."""
    destination = postings[0]["to_account_id"]
    debits = [leg for leg in postings if leg["amount"] > 0]
    if {leg["account_id"] for leg in debits} == {destination}:
        return True
    if len(debits) < 2:
        return False

    def purposes(account, kind):
        return ["spending"] if kind == "expense" else mapped[account]

    expected = (
        purposes(destination, postings[0]["destination_type"])
        if destination
        else [p for p, row in rows.items() if plan in row["commitment_ids"]]
    )
    return len(expected) == 1 and all(
        purposes(leg["account_id"], leg["type"]) == expected for leg in debits
    )


def generated_credits(conn, scope, mapped, rows):
    generated = Counter()
    review = set()
    for (plan, txn), postings in occurrence_postings(conn, scope).items():
        if not matches_destination(plan, postings, mapped, rows):
            review.add(plan)
            continue
        for leg in postings:
            if leg["amount"] < 0 and leg["type"] in ("asset", "liability"):
                generated[plan, txn, leg["account_id"], leg["id"]] -= leg["amount"]
    return generated, review


def installment_credits(conn, scope):
    """One installment alias per candidate group, regardless of the selection."""
    credits = Counter()
    balances = {}
    entries = defaultdict(list)
    allocated = defaultdict(Counter)
    for entry in conn.execute(
        f"""SELECT s.commitment_id,p.cash_account_id,p.card_account_id,
                   p.interest_account_id,p.fee_account_id,a.*
        FROM commitment_sources s JOIN commitments c ON c.id=s.commitment_id
        JOIN installments i ON i.id=s.installment_id
        JOIN installment_plans p ON p.id=i.plan_id
        JOIN installment_allocations a ON a.installment_id=i.id
        WHERE {PAYMENT_SCOPE}""",
        scope,
    ):
        plan = entry["commitment_id"]
        entries[plan].append(entry)
        if entry["kind"] in ("payment", "billed_payment"):
            account = entry["cash_account_id"]
            # The implicit credit is net of explicit allocations. Match it
            # against the same residual debit legs, even for a partial split.
            debits = allocated[entry["transaction_id"]]
            card = entry["card_account_id"]
            debits[card] += entry["amount"]
            for key in ("interest", "fee"):
                if entry[key]:
                    debit = (
                        card
                        if entry[f"{key}_charge_id"]
                        else entry[f"{key}_account_id"]
                    )
                    debits[debit] += entry[key]
        elif entry["kind"] in ("refund", "charge_refund"):
            account = entry["card_account_id"]
        else:
            continue
        credits[plan, entry["transaction_id"], account] += (
            entry["amount"] + entry["interest"] + entry["fee"]
        )

    for row in conn.execute(
        f"""SELECT s.commitment_id,c.due_date,i.principal,p.card_account_id,
                   p.interest_account_id,p.fee_account_id,b.*
        FROM commitment_sources s
        JOIN commitments c ON c.id=s.commitment_id JOIN installments i ON i.id=s.installment_id
        JOIN installment_plans p ON p.id=i.plan_id
        LEFT JOIN installment_statements b ON b.installment_id=i.id AND b.effective_date=(
            SELECT max(effective_date) FROM installment_statements
            WHERE installment_id=i.id AND effective_date<=:today)
        WHERE {PAYMENT_SCOPE}""",
        scope,
    ):
        plan = row["commitment_id"]
        statement = statement_costs(row if row["installment_id"] is not None else None)
        balance = row_balances(row["principal"], statement, entries[plan])
        unbooked = balance["unbooked_interest"] + balance["unbooked_fee"]
        balances[plan] = Bill(
            bill_month=row["due_date"][:7],
            card=row["card_account_id"],
            principal=balance["remaining"],
            booked=balance["unpaid_total"] - balance["remaining"] - unbooked,
            costs={
                row[f"{key}_account_id"]: balance[f"unbooked_{key}"]
                for key in ("interest", "fee")
                if row[f"{key}_account_id"] is not None
            },
        )
    return credits, balances, allocated


def payment_credits(conn, scope, generated, installments):
    # First sum split legs within each source. An installment allocation identifies
    # the cash account rather than an individual posting, so match at that boundary.
    payments = Counter()
    settlements = Counter()
    for plan, txn, account, posting, amount, stage in conn.execute(
        f"""SELECT c.id,t.id,p.account_id,p.id,l.allocated_amount,l.stage
        FROM commitments c JOIN commitment_allocations l ON l.commitment_id=c.id
        JOIN postings p ON p.id=l.live_posting_id AND p.txn_id=l.transaction_id
        JOIN transactions t ON t.id=p.txn_id AND t.edit_version=l.transaction_version AND t.posted=1
        WHERE {PAYMENT_SCOPE} AND {REPORTABLE}""",
        scope,
    ):
        if stage == "settlement":
            settlements[plan, txn, account] += amount
        else:
            payments[plan, txn, account, posting] += amount
    # Generated transactions and #39 both identify the exact funding posting.
    credits = Counter()
    for (plan, txn, account, _), amount in (generated | payments).items():
        credits[plan, txn, account] += amount
    prior = {
        (plan, txn, account): amount
        for plan, txn, account, amount in conn.execute(
            f"""SELECT c.id,b.transaction_id,b.account_id,b.amount FROM allocation_prior_payments b
        JOIN commitments c ON c.id=b.commitment_id WHERE {PAYMENT_SCOPE}""",
            scope,
        )
    }
    # Counter union takes the larger amount for overlapping credits only.
    paid = Counter()
    for key, amount in (credits | installments).items():
        paid[key[0]] += max(0, amount - prior.get(key, 0))
    # Only the part not already explained by an installment allocation
    # can be used to infer a payment of an outstanding charge.
    implicit = defaultdict(Counter)
    for key, value in (credits | settlements).items():
        plan, txn, _ = key
        extra = value - max(installments[key], prior.get(key, 0))
        if extra > 0:
            implicit[plan][txn] += extra
    return paid, {(plan, txn) for plan, txn, _ in prior}, implicit


def match_charges(conn, bills, implicit, allocated):
    """Apply each implicit payment to the matching statement components."""
    candidates = {
        plan: implicit[plan]
        for plan, bill in bills.items()
        if (bill.booked or bill.unbooked) and implicit[plan]
    }
    txns = list({txn for payments in candidates.values() for txn in payments})
    debits = defaultdict(Counter)
    months = {}
    for start in range(0, len(txns), 500):
        batch = txns[start : start + 500]
        params = ",".join("?" for _ in batch)
        for txn, account, value, date in conn.execute(
            f"""SELECT p.txn_id,p.account_id,p.amount,t.date FROM postings p
                JOIN transactions t ON t.id=p.txn_id
                WHERE p.txn_id IN ({params}) AND p.amount>0""",
            batch,
        ):
            months[txn] = date[:7]
            debits[txn][account] += value
    excluded = Counter()
    review = []
    ambiguous = set()
    for plan, payments in candidates.items():
        for txn, amount in payments.items():
            bill = bills[plan]
            available = debits[txn] - allocated[txn]
            remaining = bill.after_payment(amount, available)
            if remaining is not None:
                excluded[txn, bill.card] += bill.booked - remaining.booked
                bills[plan] = remaining
                continue
            ambiguous.add(plan)
            withheld = min(available[bill.card], amount)
            if not withheld:
                # An unmatched expense needs schedule review but does not
                # put any card principal or payment-month average on hold.
                continue
            excluded[txn, bill.card] += withheld
            review.append(
                dict(
                    status="needs_review",
                    commitment_id=plan,
                    transaction_id=txn,
                    payment_month=months[txn],
                    bill_month=bill.bill_month,
                    account_id=bill.card,
                    amount=str(withheld),
                )
            )
    return excluded, review, ambiguous


def planned(conn, start, month, rows):
    plans = []
    pending = Counter()
    mapped = owners(rows)
    destinations, expenses = source_details(conn, month)
    scope = dict(
        start=start + "-01",
        end=month + "-31",
        month=month,
        today=now().date().isoformat(),
    )
    generated, review = generated_credits(conn, scope, mapped, rows)
    installments, balances, allocated = installment_credits(conn, scope)
    paid, prior, implicit = payment_credits(conn, scope, generated, installments)
    excluded, payment_reviews, ambiguous = match_charges(
        conn, balances, implicit, allocated
    )
    review.update(
        row[0] for row in conn.execute("SELECT commitment_id FROM allocation_review")
    )
    for c in confirmed_schedules(conn, month):
        # Settlement is a second stage of the same obligation.
        linked = stage_totals(
            link
            for link in c["allocations"]
            if (c["id"], link["transaction_id"]) not in prior
        )
        trusted = max(linked.values())
        held = c["id"] in ambiguous or (
            c["id"] in review and trusted < int(c["amount"])
        )
        covered = trusted if held else max(linked["settlement"], paid[c["id"]])
        amount = max(0, int(c["amount"]) - covered)
        costs = 0
        if not held and (bill := balances.get(c["id"])):
            # A booked charge is already spending even before the card is paid.
            if c["source_kind"] == "installment":
                amount = min(amount, bill.principal + bill.booked + bill.unbooked)
            amount = max(0, amount - bill.booked)
            costs = min(amount, bill.unbooked)
        purposes = [p for p, row in rows.items() if c["id"] in row["commitment_ids"]]
        if not purposes:
            accounts = destinations[c["id"]]
            inferred = {p for i in accounts for p in mapped[i]}
            if c["category_id"] is not None or c["id"] in expenses:
                inferred.add("spending")
            purposes = sorted(inferred)
        # The schedule account funds the outflow. It never implies a destination.
        source = mapped[c["account_id"]]
        if held:
            status = "needs_review"
        elif len(source) > 1 or len(purposes) > 1:
            status = "pending_duplicate"
        elif not purposes:
            status = "pending_unmapped"
        else:
            status = "confirmed"
            destination = purposes[0]
            if source == purposes:
                amount = 0
            elif source and source[0] in ("savings", "investment"):
                pending[source[0]] -= amount
            costs = min(costs, amount)
            pending["spending"] += costs
            pending[destination] += amount - costs
        plans.append(
            dict(
                id=c["id"],
                title=c["title"],
                amount=str(amount),
                purposes=purposes,
                status=status,
            )
        )
    return plans, pending, excluded, payment_reviews


def installment_debits(conn, start, month):
    """Separate explicit repayments from charges and reversals on each card."""
    principal = Counter()
    excluded = Counter()
    reversed_expenses = Counter()
    for entry in conn.execute(
        """SELECT a.*,p.card_account_id,d.type AS purchase_type
        FROM installment_allocations a JOIN transactions t ON t.id=a.transaction_id
        JOIN installments i ON i.id=a.installment_id JOIN installment_plans p ON p.id=i.plan_id
        JOIN accounts d ON d.id=p.debit_account_id
        WHERE t.date BETWEEN ? AND ? AND a.kind IN ('payment','refund','charge_refund','billed_payment')""",
        (start + "-01", month + "-31"),
    ):
        txn = entry["transaction_id"]
        if entry["kind"] in ("payment", "billed_payment"):
            principal[txn, entry["card_account_id"]] += entry["amount"]
            amount = sum(
                entry[k]
                for k in ("interest", "fee")
                if entry[k + "_charge_id"] is not None
            )
        else:
            amount = entry["amount"] + entry["interest"] + entry["fee"]
            if entry["kind"] == "charge_refund" or entry["purchase_type"] == "expense":
                reversed_expenses[txn] += amount
        excluded[txn, entry["card_account_id"]] += amount
    return principal, excluded, reversed_expenses


def principal_payments(transactions, accounts, confirmed, excluded, refunds):
    """Only actual reductions count. Cancel refinancing inside each transaction."""
    paid = Counter()
    for txn, postings in transactions.items():
        offset = max(0, refunds[txn]) - sum(
            value for i, value in postings.items() if i in accounts and value < 0
        )
        for i, value in postings.items():
            if i in accounts and value > 0:
                # A matched cash/card pair cannot also be an unrelated refund.
                principal = min(value, confirmed[txn, i])
                unmatched = max(0, value - principal - excluded[txn, i])
                cancelled = min(unmatched, offset)
                offset -= cancelled
                paid[i] += principal + unmatched - cancelled
    return paid


def allocation_report(conn, month, income_basis, rounding, months):
    period = recent_months(month, months)
    deposits = Counter()
    for s in salary_report(conn, "deposit_month")["rows"]:
        if s["deposit_month"] == month and not s["needs_relink"]:
            deposits[s["transaction_id"]] += int(s["actual"])
    salary = sum(deposits.values())
    other = Counter()
    net = defaultdict(Counter)
    expense_accounts = {}
    spending = Counter()
    debts = defaultdict(lambda: defaultdict(Counter))
    allocated_principal, excluded, reversals = installment_debits(
        conn, period[0], month
    )
    refunds = Counter()
    for leg in ledger(conn, period[0], month):
        posting_month = leg["month"]
        if leg["type"] == "income":
            if posting_month == month:
                other[leg["id"]] -= leg["amount"]
        elif leg["type"] == "expense":
            spending[posting_month] += leg["amount"]
            if leg["amount"] < 0:
                refunds[leg["id"]] -= leg["amount"]
            if posting_month == month:
                expense_accounts[leg["account_id"]] = leg["name"]
        elif leg["type"] == "liability":
            debts[posting_month][leg["id"]][leg["account_id"]] += leg["amount"]
        else:
            net[posting_month][leg["account_id"]] += leg["amount"]
            if leg["amount"] > 0:
                # Refunds received into assets do not reduce card principal.
                refunds[leg["id"]] -= leg["amount"]
    extra = sum(
        value - min(max(0, value), deposits[tid]) for tid, value in other.items()
    )
    income = salary + (extra if income_basis == "total_income" else 0)
    refunds.subtract(reversals)
    history = {key: targets(conn, key) for key in period}
    rows = history[month]
    plans, pending, booked, payment_reviews = planned(conn, period[0], month, rows)
    uncertain = defaultdict(set)
    for item in payment_reviews:
        uncertain[item["payment_month"]].add(item["account_id"])
    excluded.update(booked)
    for key in period:
        liabilities = set(history[key]["debt_principal"]["account_ids"])
        net[key].update(
            principal_payments(
                debts[key], liabilities, allocated_principal, excluded, refunds
            )
        )
        monthly_actuals(history[key], net[key], spending[key])
        debt = history[key]["debt_principal"]
        if liabilities & uncertain[key] and debt["status"] == "confirmed":
            debt["status"] = "needs_review"
    balance = income
    for purpose, row in rows.items():
        confirmed = [
            m[purpose] for m in history.values() if m[purpose]["status"] == "confirmed"
        ]
        row["average"] = average([r["actual"] for r in confirmed])
        row["confirmed_months"] = len(confirmed)
        row["account_averages"] = {
            i: average(
                [
                    int(m[purpose]["net"][i])
                    for key, m in history.items()
                    if m[purpose]["status"] in ("confirmed", "needs_review")
                    and i in m[purpose]["net"]
                    and i not in uncertain[key]
                ]
            )
            for i in row["net"]
        }
        balance -= row["actual"] + pending[purpose]
        row.update(measures(row, row["actual"], pending[purpose], income, rounding))
    return dict(
        salary=str(salary),
        non_salary_income=str(extra),
        income=str(income),
        period=period,
        unallocated=str(balance),
        rows=rows,
        plans=plans,
        payment_reviews=[
            r for r in payment_reviews if month in (r["payment_month"], r["bill_month"])
        ],
        accounts=[dict(a) for a in conn.execute(ELIGIBLE)],
        expense_accounts=[
            dict(id=i, name=name) for i, name in expense_accounts.items()
        ],
    )
