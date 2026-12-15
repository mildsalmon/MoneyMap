"""v19. Conflicts are derived from the current month’s mappings."""


def migrate_allocations(conn):
    from .database import _execute_script

    _execute_script(
        conn,
        """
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
