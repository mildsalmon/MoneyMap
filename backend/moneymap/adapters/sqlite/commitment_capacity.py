"""Check cash evidence inside the write transaction that introduces a link."""

from collections import Counter, defaultdict

from moneymap.domain.errors import DomainConflictError


def check_confirmation(conn, bill):
    if conn.execute("PRAGMA user_version").fetchone()[0] < 19:
        return
    for (transaction,) in conn.execute(
        """SELECT transaction_id FROM allocation_occurrences
           WHERE commitment_id=? AND transaction_id IS NOT NULL
           UNION SELECT a.transaction_id FROM commitment_sources s
           JOIN installment_allocations a ON a.installment_id=s.installment_id
           WHERE s.commitment_id=? AND a.kind IN ('payment','billed_payment')""",
        (bill, bill),
    ):
        check_withdrawal(conn, transaction)


def check_withdrawal(conn, transaction):
    # Older ledgers can record installment payments before schedules exist.
    if conn.execute("PRAGMA user_version").fetchone()[0] < 19:
        return

    # Per-posting explicit capacity is checked by the schedule writer.
    # Installment records identify the funding account, not a posting ID.
    # Count overlapping evidence once per bill, then add *different* bills.
    explicit = defaultdict(Counter)
    for bill, account, posting, stage, amount in conn.execute(
        """SELECT l.commitment_id,p.account_id,p.id,l.stage,l.allocated_amount
           FROM postings p JOIN commitment_allocations l ON l.live_posting_id=p.id
           JOIN transactions t ON t.id=p.txn_id AND t.edit_version=l.transaction_version
           WHERE p.txn_id=? AND l.transaction_id=t.id AND p.amount<0""",
        (transaction,),
    ):
        explicit[bill, account, posting][stage] += amount
    claimed = Counter()
    for (bill, account, _), stages in explicit.items():
        claimed[bill, account] += max(stages.values())

    installments = Counter()
    for bill, account, principal, interest, fee in conn.execute(
        """SELECT s.commitment_id,p.cash_account_id,a.amount,a.interest,a.fee
           FROM installment_allocations a JOIN commitment_sources s ON s.installment_id=a.installment_id
           JOIN installments i ON i.id=a.installment_id JOIN installment_plans p ON p.id=i.plan_id
           WHERE a.transaction_id=? AND a.kind IN ('payment','billed_payment')""",
        (transaction,),
    ):
        installments[bill, account] += principal + interest + fee

    capacity = Counter()
    for account, amount in conn.execute(
        "SELECT account_id,amount FROM postings WHERE txn_id=? AND amount<0",
        (transaction,),
    ):
        capacity[account] -= amount
    automatic = Counter()
    for bill, amount in conn.execute(
        """SELECT c.id,c.amount FROM allocation_occurrences o JOIN commitments c ON c.id=o.commitment_id
           WHERE o.transaction_id=?""",
        (transaction,),
    ):
        for account, available in capacity.items():
            automatic[bill, account] = min(available, amount)

    used = Counter()
    for (_, account), amount in (claimed | installments | automatic).items():
        used[account] += amount
        if used[account] > capacity[account]:
            raise DomainConflictError(
                "다른 일정의 자동 기장·할부 배분을 포함하면 출금 분개 금액을 초과합니다"
            )
