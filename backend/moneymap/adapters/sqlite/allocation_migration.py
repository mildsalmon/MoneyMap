"""v19. Conflicts are derived from the current month’s mappings."""

from collections import Counter, defaultdict
from itertools import groupby

from moneymap.domain.scenario import ACTUAL_SCENARIO_ID

from .krw_reporting import KRW_TRANSACTION


def _review_detached_rules(conn):
    """A matching detached payment warrants review, never an automatic link."""
    bills = defaultdict(list)
    for plan, day, amount, source, destination, interest, fee in conn.execute(
        """SELECT c.id,c.occurrence_date,c.amount,c.account_id,s.to_account_id,
                  p.interest_account_id,p.fee_account_id
           FROM commitments c JOIN commitment_sources s ON s.commitment_id=c.id
           LEFT JOIN installments i ON i.id=s.installment_id
           LEFT JOIN installment_plans p ON p.id=i.plan_id
           WHERE c.source_kind IN ('installment','planned') AND NOT EXISTS (
             SELECT 1 FROM commitment_sources r WHERE r.commitment_id=c.id AND r.rule_id IS NOT NULL
           )"""
    ):
        accounts = {destination, interest, fee} - {None}
        bills[day, amount].append((plan, source, destination, accounts))
    if not bills:
        return

    legs = conn.execute(
        f"""
        SELECT t.id,t.date,p.account_id,p.amount FROM transactions t
        JOIN postings p ON p.txn_id=t.id
        WHERE t.scenario_id=? AND t.posted=1 AND t.entry_origin='rule'
          AND t.source_rule_id IS NULL AND {KRW_TRANSACTION}
        ORDER BY t.id
    """,
        (ACTUAL_SCENARIO_ID,),
    )
    review = set()
    for (_, day), postings in groupby(legs, key=lambda row: (row[0], row[1])):
        # Sum each side once. A join of debit and credit legs would multiply
        # split postings, and SQLite SUM could overflow on a compound entry.
        credits, debits = Counter(), Counter()
        for _, _, account, value in postings:
            if value < 0:
                credits[account] -= value
            else:
                debits[account] += value
        amount = sum(credits.values())
        for plan, source, destination, accounts in bills.get((day, amount), ()):
            # Direct statement costs can accompany the card debit. Costs
            # alone cannot identify which card was paid.
            if (
                source in credits
                and debits[destination] > 0
                and sum(debits[i] for i in accounts) == amount
            ):
                review.add(plan)
    conn.executemany(
        "INSERT OR IGNORE INTO allocation_review VALUES(?)",
        ((plan,) for plan in review),
    )


def migrate_allocations(conn):
    from .database import _execute_script

    _execute_script(
        conn,
        """
-- Either confirmation or materialization can happen first. Keep the link
-- when deleting a rule detaches its transactions and cascades source aliases.
CREATE TABLE allocation_occurrences (
 commitment_id INTEGER NOT NULL REFERENCES commitments(id) ON DELETE CASCADE,
 transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
 to_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
 UNIQUE(commitment_id,transaction_id)
);
CREATE INDEX allocation_occurrence_transaction ON allocation_occurrences(transaction_id);

INSERT INTO allocation_occurrences
 SELECT s.commitment_id,t.id,s.to_account_id FROM commitment_sources s
 JOIN commitments c ON c.id=s.commitment_id
 JOIN transactions t ON t.source_rule_id=s.rule_id AND t.date=c.occurrence_date;

CREATE TRIGGER allocation_confirmed_rule AFTER INSERT ON commitment_sources
WHEN NEW.rule_id IS NOT NULL
BEGIN
 INSERT INTO allocation_occurrences
 SELECT NEW.commitment_id,t.id,NEW.to_account_id FROM transactions t
 JOIN commitments c ON c.id=NEW.commitment_id
 WHERE t.source_rule_id=NEW.rule_id AND t.date=c.occurrence_date;
END;

CREATE TRIGGER allocation_posted_rule AFTER INSERT ON transactions
WHEN NEW.source_rule_id IS NOT NULL
BEGIN
 INSERT INTO allocation_occurrences
 SELECT s.commitment_id,NEW.id,s.to_account_id FROM commitment_sources s
 JOIN commitments c ON c.id=s.commitment_id
 WHERE s.rule_id=NEW.source_rule_id AND c.occurrence_date=NEW.date;
END;

-- An installment candidate freezes the remaining balance. Capture credits
-- already reflected in it, even when the same payment is later linked in #39.
CREATE TABLE allocation_prior_payments (
 commitment_id INTEGER NOT NULL REFERENCES commitments(id) ON DELETE CASCADE,
 transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
 account_id INTEGER NOT NULL REFERENCES accounts(id),
 amount INTEGER NOT NULL,
 PRIMARY KEY(commitment_id,transaction_id,account_id)
);
CREATE TRIGGER allocation_confirmed_installment AFTER INSERT ON commitment_sources
WHEN NEW.installment_id IS NOT NULL
BEGIN
 INSERT INTO allocation_prior_payments
 SELECT NEW.commitment_id,a.transaction_id,
        CASE WHEN a.kind IN ('refund','charge_refund') THEN p.card_account_id ELSE p.cash_account_id END,
        a.amount+a.interest+a.fee
 FROM installment_allocations a JOIN installments i ON i.id=a.installment_id
 JOIN installment_plans p ON p.id=i.plan_id
 WHERE i.id=NEW.installment_id
 AND a.kind IN ('payment','billed_payment','refund','charge_refund');
END;

-- v18 cannot reconstruct an already detached rule or the timing of a
-- payment against a partially confirmed installment. Wait for #39 review.
CREATE TABLE allocation_review (
 commitment_id INTEGER PRIMARY KEY REFERENCES commitments(id) ON DELETE CASCADE
);
INSERT INTO allocation_review
 SELECT c.id FROM commitments c
 WHERE (c.source_kind='recurring_rule' AND NOT EXISTS (
   SELECT 1 FROM commitment_sources s WHERE s.commitment_id=c.id AND s.rule_id IS NOT NULL
 )) OR EXISTS (
   SELECT 1 FROM commitment_sources s JOIN installments i ON s.installment_id=i.id
   JOIN installment_allocations a ON a.installment_id=i.id
   LEFT JOIN installment_statements b ON b.installment_id=i.id AND b.effective_date=(
     SELECT max(effective_date) FROM installment_statements WHERE installment_id=i.id
   )
   WHERE s.commitment_id=c.id AND a.kind IN ('payment','billed_payment','refund','charge_refund')
   -- The full bill includes costs. A partial balance may equal the original principal.
   AND c.amount<>i.principal+coalesce(b.interest,0)-coalesce(b.cancelled_interest,0)
                             +coalesce(b.fee,0)+coalesce(b.early_fee,0)
 );

""",
    )
    _review_detached_rules(conn)
    _execute_script(
        conn,
        """
-- A v18 installment allocation may predate confirmation. Do not use it
-- a second time as evidence that the frozen remainder has been paid.
INSERT INTO allocation_prior_payments
 SELECT r.commitment_id,a.transaction_id,
        CASE WHEN a.kind IN ('refund','charge_refund') THEN p.card_account_id ELSE p.cash_account_id END,
        a.amount+a.interest+a.fee
 FROM allocation_review r JOIN commitment_sources s ON s.commitment_id=r.commitment_id
 JOIN installments i ON i.id=s.installment_id JOIN installment_plans p ON p.id=i.plan_id
 JOIN installment_allocations a ON a.installment_id=i.id
 WHERE a.kind IN ('payment','billed_payment','refund','charge_refund');

CREATE TABLE allocation_targets (
 id INTEGER PRIMARY KEY,
 month TEXT NOT NULL CHECK(month > '0000-12' AND month GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]' AND substr(month,6) BETWEEN '01' AND '12'),
 purpose TEXT NOT NULL CHECK(purpose IN ('spending','savings','investment','debt_principal')),
 target_amount INTEGER CHECK(typeof(target_amount)='integer' AND target_amount>=0 OR target_amount IS NULL),
 target_ratio TEXT CHECK(target_ratio IS NULL OR (
   typeof(target_ratio)='text' AND target_ratio NOT GLOB '*[^0-9.]*'
   AND instr(target_ratio || '.', '.') BETWEEN 2 AND 4
   AND (instr(target_ratio,'.')=0 OR (
     length(target_ratio)-instr(target_ratio,'.') BETWEEN 1 AND 18
     AND target_ratio NOT GLOB '*.*.*'
   ))
   AND (CAST(target_ratio AS INTEGER)<100 OR rtrim(rtrim(target_ratio,'0'),'.')='100' OR target_ratio='100')
 )),
 version INTEGER NOT NULL CHECK(version>0),
 CHECK((target_amount IS NULL) <> (target_ratio IS NULL)),
 UNIQUE(month,purpose)
);
CREATE TABLE allocation_accounts (
 target_id INTEGER NOT NULL REFERENCES allocation_targets(id),
 account_id INTEGER NOT NULL REFERENCES accounts(id),
 PRIMARY KEY(target_id,account_id)
);
CREATE TABLE allocation_plans (
 target_id INTEGER NOT NULL REFERENCES allocation_targets(id),
 commitment_id INTEGER NOT NULL REFERENCES commitments(id),
 PRIMARY KEY(target_id,commitment_id)
);
CREATE TABLE allocation_requests (
 request_id TEXT PRIMARY KEY,
 payload_hash TEXT NOT NULL,
 target_id INTEGER NOT NULL REFERENCES allocation_targets(id),
 result_version INTEGER NOT NULL
);
""",
    )
