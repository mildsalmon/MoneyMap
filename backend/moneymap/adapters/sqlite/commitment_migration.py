"""Schedule migrations never change ledger entries."""


def migrate_planned_evidence(conn):
    conn.execute("ALTER TABLE commitment_sources ADD COLUMN planned_evidence TEXT")


def migrate_commitments(conn):
    from .database import _execute_script

    _execute_script(
        conn,
        """
CREATE TABLE commitments (
 id INTEGER PRIMARY KEY,
 source_kind TEXT NOT NULL CHECK(source_kind IN ('manual','recurring_rule','installment','planned')),
 source_id TEXT NOT NULL,
 occurrence_date TEXT NOT NULL,
 title TEXT NOT NULL,
 account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
 category_id INTEGER REFERENCES living_categories(id) ON DELETE SET NULL,
 due_date TEXT NOT NULL,
 settlement_date TEXT,
 amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount>0),
 currency TEXT NOT NULL CHECK(currency='KRW'),
 resolution TEXT NOT NULL CHECK(resolution IN ('single','confirmed')),
 version INTEGER NOT NULL CHECK(version>0)
);
CREATE TABLE commitment_sources (
 occurrence_key TEXT PRIMARY KEY,
 rule_id INTEGER REFERENCES recurring_rules(id) ON DELETE CASCADE,
 installment_id INTEGER REFERENCES installments(id) ON DELETE CASCADE,
 planned_id INTEGER REFERENCES transactions(id) ON DELETE CASCADE,
 to_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
 commitment_id INTEGER NOT NULL REFERENCES commitments(id)
);
CREATE TABLE commitment_card_splits (
 occurrence_key TEXT NOT NULL REFERENCES commitment_sources(occurrence_key) ON DELETE CASCADE,
 card_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount>0),
 PRIMARY KEY(occurrence_key,card_id)
);
CREATE TABLE commitment_allocations (
 id INTEGER PRIMARY KEY,
 commitment_id INTEGER NOT NULL REFERENCES commitments(id),
 stage TEXT NOT NULL CHECK(stage IN ('payment','settlement')),
 transaction_id INTEGER NOT NULL,
 transaction_version TEXT NOT NULL,
 original_posting_id INTEGER NOT NULL,
 live_posting_id INTEGER REFERENCES postings(id) ON DELETE SET NULL,
 allocated_amount INTEGER NOT NULL CHECK(typeof(allocated_amount)='integer' AND allocated_amount>0),
 allocated_date TEXT NOT NULL
);
CREATE INDEX commitment_links ON commitment_allocations(live_posting_id);
CREATE INDEX commitment_history ON commitment_allocations(commitment_id);
CREATE TABLE commitment_requests (
 request_id TEXT PRIMARY KEY,
 payload_hash TEXT NOT NULL,
 commitment_id INTEGER NOT NULL REFERENCES commitments(id),
 result_version INTEGER NOT NULL
);
""",
    )
