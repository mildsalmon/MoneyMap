"""v20: contract evidence, separate from ledger and monthly targets."""


def migrate_loans(conn):
    from .database import _execute_script

    _execute_script(
        conn,
        """
CREATE TABLE loans (
 id INTEGER PRIMARY KEY,
 account_id INTEGER NOT NULL REFERENCES accounts(id),
 name TEXT NOT NULL CHECK(length(trim(name))>0),
 currency TEXT NOT NULL DEFAULT 'KRW' CHECK(currency='KRW'),
 opening_principal INTEGER NOT NULL CHECK(typeof(opening_principal)='integer' AND opening_principal>=0),
 credit_limit INTEGER CHECK(credit_limit IS NULL OR (typeof(credit_limit)='integer' AND credit_limit>0)),
 version INTEGER NOT NULL CHECK(version>0)
);
CREATE TABLE loan_rate_history (
 loan_id INTEGER NOT NULL REFERENCES loans(id),
 effective_date TEXT NOT NULL CHECK(date(effective_date,'+0 days') IS effective_date AND effective_date>'0000-12-31'),
 annual_rate TEXT NOT NULL CHECK(annual_rate GLOB '[0-9]*' AND annual_rate NOT GLOB '*[^0-9.]*'
   AND annual_rate NOT GLOB '*.*.*' AND annual_rate NOT GLOB '*.'),
 PRIMARY KEY(loan_id,effective_date)
);
CREATE TABLE loan_statements (
 loan_id INTEGER NOT NULL REFERENCES loans(id),
 statement_date TEXT NOT NULL CHECK(date(statement_date,'+0 days') IS statement_date AND statement_date>'0000-12-31'),
 statement_balance INTEGER NOT NULL CHECK(typeof(statement_balance)='integer' AND statement_balance>=0),
 principal INTEGER CHECK(principal IS NULL OR (typeof(principal)='integer' AND principal>=0)),
 interest INTEGER CHECK(interest IS NULL OR (typeof(interest)='integer' AND interest>=0)),
 memo TEXT NOT NULL,
 PRIMARY KEY(loan_id,statement_date)
);
CREATE TABLE loan_allocations (
 id INTEGER PRIMARY KEY,
 loan_id INTEGER NOT NULL REFERENCES loans(id),
 kind TEXT NOT NULL CHECK(kind IN ('drawdown','regular_principal','extra_principal','interest')),
 transaction_id INTEGER NOT NULL,
 original_posting_id INTEGER NOT NULL,
 live_posting_id INTEGER REFERENCES postings(id) ON DELETE SET NULL,
 transaction_version TEXT NOT NULL,
 posting_amount INTEGER NOT NULL CHECK(typeof(posting_amount)='integer' AND posting_amount<>0),
 posting_date TEXT NOT NULL,
 allocated_amount INTEGER NOT NULL CHECK(typeof(allocated_amount)='integer' AND allocated_amount>0),
 statement_date TEXT,
 FOREIGN KEY(loan_id,statement_date) REFERENCES loan_statements(loan_id,statement_date)
);
CREATE INDEX loan_live_posting ON loan_allocations(live_posting_id);
CREATE INDEX loan_entries ON loan_allocations(loan_id,posting_date);
CREATE TABLE loan_requests (
 request_id TEXT PRIMARY KEY,
 payload_hash TEXT NOT NULL,
 loan_id INTEGER NOT NULL REFERENCES loans(id),
 result_version INTEGER NOT NULL
);
""",
    )
