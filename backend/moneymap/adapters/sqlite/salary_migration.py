"""v17. Retain original identifiers even if SQLite later reuses a rowid."""


def migrate_salaries(conn):
    conn.execute("""CREATE TABLE salaries (
        id INTEGER PRIMARY KEY,
        pay_month TEXT NOT NULL CHECK(length(pay_month)=7),
        transaction_id INTEGER NOT NULL,
        posting_id INTEGER NOT NULL,
        live_posting_id INTEGER UNIQUE REFERENCES postings(id) ON DELETE SET NULL,
        currency TEXT NOT NULL CHECK(currency='KRW'),
        version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version>0),
        CHECK(live_posting_id IS NULL OR live_posting_id=posting_id))""")
    conn.execute("""CREATE TABLE salary_items (
        salary_id INTEGER NOT NULL REFERENCES salaries(id),
        position INTEGER NOT NULL,
        name TEXT NOT NULL CHECK(length(trim(name))>0),
        kind TEXT NOT NULL CHECK(kind IN ('earning','deduction')),
        amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount>0),
        PRIMARY KEY(salary_id,position))""")
    conn.execute("""CREATE TABLE salary_requests (
        request_id TEXT PRIMARY KEY,
        payload_hash TEXT NOT NULL,
        salary_id INTEGER NOT NULL REFERENCES salaries(id),
        result_version INTEGER NOT NULL)""")
