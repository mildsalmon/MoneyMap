from uuid import uuid4

import test_api
import test_commitments as schedules
from test_allocations import transfer

client = test_api.client


def post(client, body, status=200):
    response = client.post("/api/projects", json=body)
    assert response.status_code == status, response.text
    return response.json()


def report(client):
    response = client.get("/api/projects")
    assert response.is_success, response.text
    return response.json()


def plan(**stage):
    return dict(
        request_id=str(uuid4()),
        version=0,
        project=dict(
            title="새집",
            sources=[dict(name="예금", limit="60"), dict(name="적금", limit="30")],
            stages=[
                dict(
                    name="계약금",
                    due_date="2026-01-10",
                    required="100",
                    funding=["60", "30"],
                    **stage,
                )
            ],
        ),
    )


def test_stage_totals_and_capacity(client):
    schedule = schedules.save(client, schedules.schedule())
    command = plan(schedule=schedule)
    receipt = post(client, command)
    assert post(client, command) == receipt
    post(client, dict(command, version=1), 409)
    data = report(client)
    line = data["projects"][0]["totals"][0]
    assert (line["shortfall"], line["remaining"]) == ("10", "100")
    command.update(receipt, request_id=str(uuid4()))
    command["project"]["stages"].append(
        dict(name="잔금", due_date="2026-02-01", required="1", funding=["1", "0"])
    )
    post(client, command, 409)
    assert report(client) == data
    schedules.save(client, schedules.schedule(**schedule, amount="50"))
    assert report(client)["projects"][0]["totals"][0]["schedule_changed"]


def test_shared_payment_limit_proof_and_deleted_source(client):
    bank = test_api.make_account(client, "통장", "asset")
    cost = test_api.make_account(client, "계약금", "expense")
    txn = transfer(client, cost, bank, 55)
    before = client.get("/api/balances").json()
    row = report(client)["postings"][0]
    assert row["amount"] == "55"
    payment = dict(
        posting_id=row["posting_id"],
        transaction_id=txn["id"],
        transaction_version=txn["version"],
        amount="40",
    )
    command = plan(payments=[dict(payment)])
    receipt = post(client, command)
    line = report(client)["projects"][0]["totals"][0]
    assert line["remaining"] == "60" and line["missing"] == 1
    post(client, plan(payments=[dict(payment, amount="16")]), 409)
    post(client, plan(payments=[dict(payment, amount="15")]))
    payment.update(source="예금", purpose="계약", reference="A-1")
    changed = dict(plan(payments=[payment]), **receipt, request_id=str(uuid4()))
    post(client, changed)
    assert post(client, command) == receipt
    post(client, dict(changed, request_id=str(uuid4())), 409)
    assert report(client)["projects"][0]["totals"][0]["missing"] == 0
    assert client.get("/api/balances").json() == before
    assert client.delete(f"/api/transactions/{txn['id']}").is_success
    transfer(client, cost, bank, 55)
    line = report(client)["projects"][0]["totals"][0]
    assert line["remaining"] == "100" and line["recheck"] == [0]
    post(client, plan(payments=[payment]), 409)


def test_project_migration_can_restore_after_failure(tmp_path):
    from contextlib import closing
    from unittest.mock import patch

    import pytest
    from moneymap.adapters.sqlite import connect, database, init_db
    from moneymap.adapters.sqlite.project_migration import migrate_projects

    old = database.MIGRATIONS[: database.MIGRATIONS.index(migrate_projects)]

    def fail(conn):
        migrate_projects(conn)
        raise RuntimeError("interrupted")

    with closing(connect(str(tmp_path / "source.db"))) as conn:
        with patch.object(database, "MIGRATIONS", old):
            init_db(conn)
        with (
            patch.object(database, "MIGRATIONS", (*old, fail)),
            pytest.raises(RuntimeError, match="interrupted"),
        ):
            init_db(conn)
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='projects'"
        ).fetchone()
    (backup,) = (tmp_path / "backups").glob("migration-*.db")
    with (
        closing(connect(str(backup))) as source,
        closing(connect(str(tmp_path / "restore.db"))) as restored,
    ):
        source.backup(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == len(old)
        init_db(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("SELECT * FROM projects").fetchall() == []
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []
