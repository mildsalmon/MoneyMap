def migrate_projects(conn):
    conn.execute("""CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        version INTEGER NOT NULL CHECK(version>0),
        plan TEXT NOT NULL CHECK(json_valid(plan)))""")
    conn.execute("""CREATE TABLE project_requests (
        request_id TEXT PRIMARY KEY, digest TEXT NOT NULL,
        project_id INTEGER NOT NULL REFERENCES projects(id), version INTEGER NOT NULL)""")
