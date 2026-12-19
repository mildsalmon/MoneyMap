import hashlib
import json
import sqlite3
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

import pytest
import test_api
from fastapi.testclient import TestClient
from test_cash_month import AS_OF, add_plan, cash_events, freeze, read
from test_commitments import card_rule, report, save, schedule
from test_installments import setup
from test_scenario_lifecycle import account, create
from test_transaction_edit import body as edit_body, detail, put

from moneymap.adapters.sqlite import connect, database, init_db
from moneymap.adapters.sqlite.cash_month import cash_month_report
from moneymap.adapters.sqlite.commitments import save_commitment
from moneymap.api import create_app
from moneymap.domain.commitment import SourceSelection

client = test_api.client


def selection(group):
    return dict(
        request_id=str(uuid4()),
        version=0,
        month="2026-02",
        token=group["token"],
        source_key=group["options"][0]["key"],
    )


def split_transfer(client, *, planned=True):
    bank, first, second, other = [
        account(client, name, "asset") for name in ("출금", "가", "나", "다")
    ]
    sid = create(client)["id"]
    card_rule(client, dict(cash=bank, card=first), 7, start_date="2026-02-10")
    (generated,) = client.post("/api/materialize").json()["transactions"]
    original = detail(client, generated["id"])
    change = edit_body(original)
    next(leg for leg in change["postings"] if leg["amount"] > 0)["amount"] = 4
    change["postings"].append(dict(account_id=second, amount=3))
    assert put(client, original, change).is_success
    if planned:
        add_plan(client, sid, (bank, -7), (first, 4), (second, 3))
    return sid, generated["id"], bank, first, second, other


def edit_transfer(client, txn, edit, other):
    original = detail(client, txn)
    change = edit_body(original)
    legs = change["postings"]
    first = next(leg for leg in legs if leg["amount"] > 0)
    if edit == "destination":
        first["account_id"] = other
    elif edit == "amount":
        next(leg for leg in legs if leg["amount"] == 3)["amount"] = 4
        first["amount"] = 3
    elif edit == "count":
        first["amount"] = 2
        legs.append(dict(account_id=first["account_id"], amount=2))
    elif edit == "revision":
        change["memo"] = "거래 버전 변경"
    else:
        legs.reverse()
    assert put(client, original, change).is_success


@pytest.mark.parametrize("edit", ["destination", "amount", "count", "order"])
def test_planned_split_survives_future_automatic_edit(client, edit):
    sid, txn, bank, first, second, other = split_transfer(client)
    freeze(client, bank, "planned", 7, "2026-02-15")
    save(
        client,
        schedule(
            account_id=other,
            amount="3",
            due_date="2026-02-16",
            settlement_date="2026-02-16",
        ),
    )
    edit_transfer(client, txn, edit, other)
    for scenario in [1, sid]:
        result = read(client, [other], scenario)
        assert result["baseline"] == result["scenario"]
        assert result["scenario"]["closing_balance"] == "-3"
        assert result["scenario"]["first_shortage_date"] == "2026-02-16"
        for day in (2, 10):
            (event,) = cash_events(client, scenario, [other], day)
            assert (event.date.day, event.confirmed) == (16, -3)
        posted = read(client, [other], scenario, as_of_date="2026-02-10")
        assert posted["days"][9]["actual"] == ("4" if edit == "destination" else "0")
        assert posted["scenario"]["closing_balance"] == (
            "1" if edit == "destination" else "-3"
        )
        for selected, expected in [
            ([first], "4"),
            ([second], "3"),
            ([bank, first], "-3"),
            ([bank, first, second, other], "0"),
        ]:
            before = read(client, selected, scenario)
            assert before["days"][14]["confirmed"] == expected
            assert not before["warnings"]
            assert not any(
                event.date.day == 15
                for event in cash_events(client, scenario, selected, 10)
            )


@pytest.mark.parametrize("kind", ["planned", "recurring_rule"])
@pytest.mark.parametrize("edit", ["destination", "amount", "count", "revision"])
def test_automatic_edit_invalidates_unused_split_token(client, kind, edit):
    sid, txn, bank, first, second, other = split_transfer(client)
    (group,) = report(client, month="2026-02")["candidates"]
    command = selection(group)
    command["source_key"] = next(
        item["key"] for item in group["options"] if item["kind"] == kind
    )
    edit_transfer(client, txn, edit, other)
    with closing(connect(client.app.state.db_path)) as conn:
        original = list(conn.iterdump())
        save(client, command, 409)
        assert list(conn.iterdump()) == original
    (updated,) = report(client, month="2026-02")["candidates"]
    assert group["options"] == updated["options"]
    fresh = dict(command, token=updated["token"])
    receipt = save(client, fresh)
    save(
        client,
        schedule(
            **receipt,
            account_id=bank,
            amount="7",
            due_date="2026-02-10",
            settlement_date="2026-02-15",
        ),
    )
    expected = ("4", "3", "0")
    if kind == "recurring_rule":
        if edit == "destination":
            expected = ("0", "3", "4")
        if edit == "amount":
            expected = ("3", "4", "0")
    for selected, amount in zip([first, second, other], expected, strict=True):
        result = read(client, [selected], sid)
        assert result["days"][14]["confirmed"] == amount
        assert not result["warnings"]
    edit_transfer(client, txn, "revision" if edit != "revision" else "amount", other)
    assert save(client, fresh) == receipt
    save(client, command, 409)


@pytest.mark.parametrize("planned", [True, False])
@pytest.mark.parametrize("edit", ["destination", "amount", "count", "order", "legacy"])
def test_rule_split_requires_verified_automatic_distribution(client, planned, edit):
    sid, txn, bank, first, second, other = split_transfer(client, planned=planned)
    freeze(client, bank, "recurring_rule", 7, "2026-02-15")
    if edit == "legacy":
        with closing(connect(client.app.state.db_path)) as conn:
            conn.execute("""CREATE TEMP VIEW commitment_sources AS SELECT occurrence_key,rule_id,
                installment_id,planned_id,to_account_id,commitment_id,NULL AS planned_evidence
                FROM main.commitment_sources""")
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            result = cash_month_report(conn, sid, "2026-02", AS_OF, [first])
            assert result["scenario"]["closing_balance"] == "0"
            assert result["warnings"] and conn.total_changes == 0
        return
    edit_transfer(client, txn, edit, other)
    for selected, expected in [([bank], "-7"), ([first], "4"), ([second], "3")]:
        result = read(client, selected, sid)
        assert result["scenario"]["closing_balance"] == (
            expected if edit == "order" else "0"
        )
        assert bool(result["warnings"]) == (edit != "order")
    changed = read(client, [other], sid)
    assert changed["scenario"]["closing_balance"] == "0"
    assert bool(changed["warnings"]) == (edit == "destination")
    assert not cash_events(client, sid, [bank, first, second, other])
    assert not cash_events(client, sid, [bank], 10)


@pytest.mark.parametrize("edit", ["destination", "amount", "count"])
def test_stale_split_selection_rejected_but_committed_retry_survives(client, edit):
    bank, first, second, other = [
        account(client, name, "asset") for name in ("은행", "가", "나", "다")
    ]
    sid = create(client)["id"]
    path, change = add_plan(client, sid, (bank, -7), (first, 4), (second, 3))
    before = report(client, month="2026-02")["candidates"][0]
    command = selection(before)
    postings = change["postings"]
    if edit == "destination":
        postings[1]["account_id"] = other
    elif edit == "amount":
        postings[1]["amount"], postings[2]["amount"] = 3, 4
    else:
        postings[1]["amount"] = 2
        postings.append(dict(postings[1]))
    assert client.put(path, json=change).is_success
    save(client, command, 409)
    fresh = report(client, month="2026-02")["candidates"][0]
    assert before["options"] == fresh["options"]
    command["token"] = fresh["token"]
    receipt = save(client, command)
    assert save(client, command) == receipt
    save(client, dict(command, token=before["token"]), 409)
    with closing(connect(client.app.state.db_path)) as conn:
        (row,) = conn.execute(
            "SELECT planned_evidence FROM commitment_sources"
        ).fetchall()
        assert row[0]


def test_recreated_plan_with_reused_id_requires_new_selection(client):
    bank, other = [account(client, name, "asset") for name in ("은행", "저축")]
    sid = create(client)["id"]
    path, change = add_plan(client, sid, (bank, -7), (other, 7))
    stale = selection(report(client, month="2026-02")["candidates"][0])
    assert client.delete(path, headers={"If-Match": f'"scenario-{sid}-v2"'}).is_success
    change["scenario_version"] = 3
    assert client.post(path.rsplit("/", 1)[0], json=change).is_success
    fresh = selection(report(client, month="2026-02")["candidates"][0])
    assert stale["source_key"] == fresh["source_key"]
    save(client, stale, 409)
    save(client, fresh)


def test_legacy_selection_replays_but_unused_token_requires_refresh(tmp_path):
    path = str(tmp_path / "legacy.db")
    with (
        patch.object(database, "MIGRATIONS", database.MIGRATIONS[:20]),
        TestClient(create_app(path)) as old,
    ):
        accounts = setup(old)
        bank, other = accounts["cash"], account(old, "독립", "asset")
        sid = create(old)["id"]
        add_plan(old, sid, (bank, -30), (other, -4), (accounts["card"], 34))
        first, second = report(old, month="2026-02")["candidates"]
        saved, stale = selection(first), selection(second)
        receipt = save(old, saved)
    with TestClient(create_app(path)) as upgraded:
        assert save(upgraded, saved) == receipt
        save(upgraded, stale, 409)
        (fresh,) = report(upgraded, month="2026-02")["candidates"]
        assert fresh["options"] == second["options"]
        save(upgraded, dict(stale, token=fresh["token"]))


def test_plan_selection_rolls_back_failed_receipt(client):
    accounts = setup(client)
    bank = accounts["cash"]
    sid = create(client)["id"]
    card_rule(client, accounts, start_date="2026-02-10")
    add_plan(client, sid, (bank, -30), (accounts["card"], 30))
    original = report(client, month="2026-02")
    (group,) = original["candidates"]
    command = selection(group)
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute("""CREATE TEMP TRIGGER fail_receipt BEFORE INSERT ON commitment_requests
            BEGIN SELECT RAISE(ABORT,'synthetic failure'); END""")
        before = list(conn.iterdump())
        with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
            save_commitment(conn, SourceSelection(**command))
        assert list(conn.iterdump()) == before
    assert report(client, month="2026-02") == original
    receipt = save(client, command)
    assert save(client, command) == receipt


@pytest.mark.parametrize("valid", [False, True])
def test_two_initial_receipts_hold_only_the_conflicting_split(client, valid):
    sid, txn, bank, first, second, other = split_transfer(client)
    (group,) = report(client, month="2026-02")["candidates"]
    command = selection(group)
    command["source_key"] = next(
        item["key"] for item in group["options"] if item["kind"] == "planned"
    )
    frozen = freeze(client, bank, "planned", 7, "2026-02-15")
    save(
        client,
        schedule(
            account_id=other,
            amount="3",
            due_date="2026-02-16",
            settlement_date="2026-02-16",
        ),
    )
    digest = hashlib.sha256(
        SourceSelection(**command).model_dump_json().encode()
    ).hexdigest()
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute(
            "INSERT INTO commitment_requests VALUES(?,?,?,1)",
            (command["request_id"], digest if valid else "0" * 64, frozen["id"]),
        )
        conn.commit()
    result = read(client, [bank, other], sid)
    assert result["scenario"]["closing_balance"] == "-3"
    assert len(result["warnings"]) == 1
    (event,) = cash_events(client, sid, [bank, other])
    assert (event.date.day, event.confirmed, event.aliases) == (16, -3, ())
    assert not read(client, [other], sid)["warnings"]


@pytest.mark.parametrize("proof", ["NULL", "'damaged'", "'{}'"])
def test_missing_or_damaged_plan_proof_keeps_independent_confirmation(client, proof):
    accounts = setup(client)
    bank, other = accounts["cash"], account(client, "독립", "asset")
    sid = create(client)["id"]
    card_rule(client, accounts, start_date="2026-02-10")
    add_plan(client, sid, (bank, -30), (other, -30), (accounts["card"], 60))
    freeze(client, bank, "planned", day="2026-02-15")
    freeze(client, other, "planned", day="2026-02-17")
    with closing(connect(client.app.state.db_path)) as conn:
        conn.execute(f"""CREATE TEMP VIEW commitment_sources AS SELECT occurrence_key,rule_id,
            installment_id,planned_id,to_account_id,commitment_id,
            CASE WHEN commitment_id=1 THEN {proof} ELSE planned_evidence END planned_evidence
            FROM main.commitment_sources""")
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        result = cash_month_report(conn, sid, "2026-02", AS_OF, [bank, other])
        assert result["scenario"]["closing_balance"] == "-30"
        assert result["scenario"]["first_shortage_date"] == "2026-02-17"
        assert result["warnings"]
        assert not cash_month_report(conn, sid, "2026-02", AS_OF, [other])["warnings"]
        assert conn.total_changes == 0


def test_planned_evidence_migration_restores_v20_without_backfill(tmp_path):
    migrations = database.MIGRATIONS
    with closing(connect(str(tmp_path / "synthetic.db"))) as conn:
        with patch.object(database, "MIGRATIONS", migrations[:20]):
            init_db(conn)
        conn.execute("""INSERT INTO commitments
            (source_kind,source_id,occurrence_date,title,due_date,amount,currency,resolution,version)
            VALUES ('planned','1','2026-02-10','예정','2026-02-10',30,'KRW','confirmed',1)""")
        conn.execute(
            "INSERT INTO commitment_sources(occurrence_key,commitment_id) VALUES('planned/1/1',1)"
        )
        conn.execute("INSERT INTO commitment_requests VALUES('old','digest',1,1)")
        conn.commit()
        original = list(conn.iterdump())

        def fail_after_schema(connection):
            migrations[20](connection)
            raise RuntimeError("synthetic failure")

        with patch.object(
            database, "MIGRATIONS", (*migrations[:20], fail_after_schema)
        ):
            with pytest.raises(RuntimeError, match="synthetic failure"):
                init_db(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 20
        assert list(conn.iterdump()) == original
    (saved,) = (tmp_path / "backups").glob("migration-v20-to-v21-*.db")
    manifest = json.loads(saved.with_suffix(".db.sha256.json").read_text())
    assert manifest["sha256"] == hashlib.sha256(saved.read_bytes()).hexdigest()
    with (
        closing(connect(str(saved))) as backup,
        closing(connect(str(tmp_path / "restore.db"))) as restored,
    ):
        backup.backup(restored)
        assert list(restored.iterdump()) == original
        with patch.object(database, "MIGRATIONS", migrations[:21]):
            init_db(restored)
            init_db(restored)
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 21
        assert (
            restored.execute(
                "SELECT planned_evidence FROM commitment_sources"
            ).fetchone()[0]
            is None
        )
        assert (
            restored.execute("SELECT payload_hash FROM commitment_requests").fetchone()[
                0
            ]
            == "digest"
        )
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not restored.execute("PRAGMA foreign_key_check").fetchall()
        with patch.object(database, "MIGRATIONS", migrations[:20]):
            with pytest.raises(RuntimeError, match="newer"):
                init_db(restored)
