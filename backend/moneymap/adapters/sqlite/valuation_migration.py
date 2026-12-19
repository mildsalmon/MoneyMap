def migrate_valuations(conn):
    conn.execute("""
    CREATE TABLE valuations (
      account_id INTEGER NOT NULL REFERENCES accounts(id),
      month TEXT NOT NULL,
      amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount>=0),
      include_cash INTEGER NOT NULL CHECK(include_cash IN (0,1)),
      cash_amount INTEGER CHECK(cash_amount IS NULL OR
        (include_cash=0 AND typeof(cash_amount)='integer' AND cash_amount>=0)),
      income_confirmed INTEGER NOT NULL CHECK(income_confirmed IN (0,1)),
      version INTEGER NOT NULL CHECK(version>0),
      PRIMARY KEY(account_id,month)
    )""")
    conn.execute("""
    CREATE TABLE valuation_receipts (
      account_id INTEGER NOT NULL, month TEXT NOT NULL, version INTEGER NOT NULL,
      payload TEXT NOT NULL, PRIMARY KEY(account_id,month,version),
      FOREIGN KEY(account_id,month) REFERENCES valuations(account_id,month)
    )""")
