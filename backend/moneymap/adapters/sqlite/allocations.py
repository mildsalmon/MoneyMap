import hashlib
from collections import Counter, defaultdict

from moneymap.domain.allocation import (
    PURPOSES,
    Target,
    average,
    measures,
    recent_months,
)
from moneymap.domain.commitment import stage_totals
from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.scenario import ACTUAL_SCENARIO_ID

from .commitments import confirmed_schedules
from .common import _account_write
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


def payment_credits(conn, month):
    # First sum split legs within each source. An installment allocation identifies
    # the cash account rather than an individual posting, so match at that boundary.
    generated = Counter()
    for plan, txn, account, posting, amount in conn.execute(
        f"""
        SELECT c.id,t.id,p.account_id,p.id,p.amount FROM allocation_occurrences o
        JOIN commitments c ON c.id=o.commitment_id
        JOIN transactions t ON t.id=o.transaction_id
        JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
        WHERE substr(c.due_date,1,7)=? AND p.amount<0
          AND a.type IN ('asset','liability') AND {REPORTABLE}
    """,
        (month,),
    ):
        generated[plan, txn, account, posting] -= amount
    payments = Counter()
    for plan, txn, account, posting, amount in conn.execute(
        f"""SELECT c.id,t.id,p.account_id,p.id,l.allocated_amount
        FROM commitments c JOIN commitment_allocations l ON l.commitment_id=c.id
        JOIN postings p ON p.id=l.live_posting_id AND p.txn_id=l.transaction_id
        JOIN transactions t ON t.id=p.txn_id AND t.edit_version=l.transaction_version AND t.posted=1
        WHERE substr(c.due_date,1,7)=? AND l.stage='payment' AND {REPORTABLE}""",
        (month,),
    ):
        payments[plan, txn, account, posting] += amount
    # Generated transactions and #39 both identify the exact funding posting.
    credits = Counter()
    for (plan, txn, account, _), amount in (generated | payments).items():
        credits[plan, txn, account] += amount
    installments = Counter()
    for plan, txn, account, principal, interest, fee in conn.execute(
        """SELECT c.id,a.transaction_id,p.cash_account_id,a.amount,a.interest,a.fee
        FROM commitments c JOIN commitment_sources s ON s.commitment_id=c.id
        JOIN installments i ON i.id=s.installment_id
        JOIN installment_plans p ON p.id=i.plan_id
        JOIN installment_allocations a ON a.installment_id=i.id
        WHERE substr(c.due_date,1,7)=? AND a.kind IN ('payment','billed_payment')""",
        (month,),
    ):
        installments[plan, txn, account] += principal + interest + fee
    prior = {
        (plan, txn, account): amount
        for plan, txn, account, amount in conn.execute(
            """SELECT c.id,b.transaction_id,b.account_id,b.amount FROM allocation_prior_payments b
        JOIN commitments c ON c.id=b.commitment_id WHERE substr(c.due_date,1,7)=?""",
            (month,),
        )
    }
    # Counter union takes the larger amount for overlapping credits only.
    paid = Counter()
    for key, amount in (credits | installments).items():
        paid[key[0]] += max(0, amount - prior.get(key, 0))
    return paid


def planned(conn, month, rows):
    plans = []
    pending = Counter()
    mapped = owners(rows)
    destinations, expenses = source_details(conn, month)
    paid = payment_credits(conn, month)
    review = dict(conn.execute("SELECT commitment_id,version FROM allocation_review"))
    for c in confirmed_schedules(conn, month):
        # Settlement is a second stage of the same obligation.
        settled = stage_totals(c["allocations"])["settlement"]
        amount = max(0, int(c["amount"]) - max(settled, paid[c["id"]]))
        purposes = [p for p, row in rows.items() if c["id"] in row["commitment_ids"]]
        if not purposes:
            accounts = destinations[c["id"]]
            inferred = {p for i in accounts for p in mapped[i]}
            if c["category_id"] is not None or c["id"] in expenses:
                inferred.add("spending")
            purposes = sorted(inferred)
        # The schedule account funds the outflow. It never implies a destination.
        source = mapped[c["account_id"]]
        if review.get(c["id"]) == c["version"] and amount:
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
            pending[destination] += amount
        plans.append(
            dict(
                id=c["id"],
                title=c["title"],
                amount=str(amount),
                purposes=purposes,
                status=status,
            )
        )
    return plans, pending


def principal_payments(transactions, accounts):
    """Only actual reductions count. Cancel refinancing inside each transaction."""
    paid = Counter()
    for postings in transactions.values():
        offset = -sum(
            value for i, value in postings.items() if i in accounts and value < 0
        )
        for i, value in postings.items():
            if i in accounts and value > 0:
                cancelled = min(value, offset)
                offset -= cancelled
                paid[i] += value - cancelled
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
    for leg in ledger(conn, period[0], month):
        posting_month = leg["month"]
        if leg["type"] == "income":
            if posting_month == month:
                other[leg["id"]] -= leg["amount"]
        elif leg["type"] == "expense":
            spending[posting_month] += leg["amount"]
            if posting_month == month:
                expense_accounts[leg["account_id"]] = leg["name"]
        elif leg["type"] == "liability":
            debts[posting_month][leg["id"]][leg["account_id"]] += leg["amount"]
        else:
            net[posting_month][leg["account_id"]] += leg["amount"]
    extra = sum(
        value - min(max(0, value), deposits[tid]) for tid, value in other.items()
    )
    income = salary + (extra if income_basis == "total_income" else 0)
    history = {}
    for key in period:
        history[key] = targets(conn, key)
        liabilities = set(history[key]["debt_principal"]["account_ids"])
        net[key].update(principal_payments(debts[key], liabilities))
        monthly_actuals(history[key], net[key], spending[key])
    rows = history[month]
    plans, pending = planned(conn, month, rows)
    balance = income
    for purpose, row in rows.items():
        confirmed = [
            m[purpose] for m in history.values() if m[purpose]["status"] == "confirmed"
        ]
        row["average"] = average([r["actual"] for r in confirmed])
        row["confirmed_months"] = len(confirmed)
        row["account_averages"] = {
            i: average([int(r["net"][i]) for r in confirmed if i in r["net"]])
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
        accounts=[dict(a) for a in conn.execute(ELIGIBLE)],
        expense_accounts=[
            dict(id=i, name=name) for i, name in expense_accounts.items()
        ],
    )
