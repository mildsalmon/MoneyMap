def migrate_expense_review(conn):
    # Replacing a link and restoring its old values must not restore spent capacity.
    conn.execute(
        "ALTER TABLE commitment_allocations ADD COLUMN revision INTEGER NOT NULL DEFAULT 0"
    )
    conn.execute("""CREATE TABLE expense_review (
        posting_id INTEGER PRIMARY KEY,
        transaction_version TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('candidate','excluded','unknown')),
        reason TEXT NOT NULL,
        refund_posting_id INTEGER,
        refund_version TEXT,
        version INTEGER NOT NULL CHECK(version>0))""")
    conn.execute("""CREATE TABLE expense_review_requests (
        request_id TEXT PRIMARY KEY,digest TEXT NOT NULL,version INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE expense_distributions (
        settlement_id INTEGER PRIMARY KEY, token TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version>0), shares TEXT NOT NULL CHECK(json_valid(shares)))""")
