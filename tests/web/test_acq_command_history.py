"""Real, temporary SQLite journals. All Tango operations use the fake proxy."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import threading

import pytest

from tests.web.test_acq_control_api import (
    ROOT, api, post, request_command, setup_api as control_setup, writes,
)


setup_api = control_setup
SESSION = request_command()["session_id"]


def _insert(db, command, outcome):
    result = api._receipt(command, outcome, error="")
    db.execute("INSERT INTO commands (id, request, receipt) VALUES (?,?,?)",
               (command["command_id"], json.dumps(command, sort_keys=True, separators=(",", ":")),
                json.dumps(result)))
    return result


def _legacy_journal(app):
    db = sqlite3.connect(app.config["ELYSE_CONTROL_STATE_DB"])
    db.execute("CREATE TABLE commands (id TEXT PRIMARY KEY, request TEXT NOT NULL, receipt TEXT NOT NULL)")
    return db


@pytest.mark.parametrize("final", api.journal.TERMINAL)
def test_stale_snapshots_cannot_reverse_progress_or_replace_a_final_result(setup_api, final):
    app, client, _, view, _, _ = setup_api
    assert post(setup_api).json["receipt"]["outcome"] == "QUEUED"
    command = request_command()
    result = api._receipt(command, "EXECUTING")
    control = view["runtime"]["control"]
    control["results"] = [result, dict(result, outcome="QUEUED")]
    assert client.get(ROOT).json["commands"][0]["outcome"] == "EXECUTING"
    control["results"] = [dict(result, outcome="QUEUED"), dict(result, command_id=[]),
                          dict(result, outcome="FAILED", hardware_acknowledged=True),
                          dict(result, outcome="FAILED", session_id="e" * 32),
                          dict(result, outcome="FAILED", operation="prema.start")]
    assert client.get(ROOT).json["commands"][0]["outcome"] == "EXECUTING"
    control["results"] = [dict(result, outcome=final, native_error="original")]
    saved = client.get(ROOT).json["commands"][0]
    assert saved == api._receipt(command, final, error="original")
    other = "FAILED" if final != "FAILED" else "COMPLETED"
    control["results"] = [dict(result, outcome="QUEUED"), result, dict(result, outcome=final),
                          dict(result, outcome=other, error="conflict", lease="private")]
    for _ in range(2):
        assert client.get(ROOT).json["commands"] == [saved]
    assert post(setup_api).json["receipt"] == saved
    with app.app_context(), closing(api._database()) as db:
        rows = db.execute("SELECT id, outcome, receipt, source FROM command_conflicts").fetchall()
    assert len(rows) == 1
    key, outcome, receipt, source = rows[0]
    assert (key, outcome, source) == (command["command_id"], other, "snapshot")
    assert json.loads(receipt) == api._receipt(command, other, error="conflict")


@pytest.mark.parametrize("late", ["QUEUED", "FAILED", "timeout", "mismatch"])
def test_dispatch_returning_after_reconciliation_also_returns_the_durable_result(setup_api, monkeypatch, late):
    app, _, _, _, _, proxy = setup_api
    command = request_command()
    completed = api._receipt(command, "COMPLETED", error="")

    def delayed_reply(name, body):
        assert json.loads(body) == command
        assert api._history()[0]["outcome"] == "INDETERMINATE"
        assert api._history([completed], SESSION) == [completed]
        if late == "timeout":
            raise TimeoutError("simulated lost reply")
        if late == "mismatch":
            return json.dumps(dict(completed, command_id="f" * 32))
        return json.dumps(api._receipt(command, late))

    monkeypatch.setattr(proxy, "command_inout", delayed_reply)
    assert post(setup_api).json["receipt"] == completed
    assert post(setup_api).json == dict(schema_version=1, receipt=completed, duplicate=True)
    with app.app_context(), closing(api._database()) as db:
        conflicts = db.execute("SELECT outcome, source FROM command_conflicts").fetchall()
    assert conflicts == ([("FAILED", "dispatch")] if late == "FAILED" else [])


def test_unchanged_ledger_never_starts_a_write_transaction(setup_api, monkeypatch):
    app = setup_api[0]
    statements = []
    connect = api._database

    def traced():
        db = connect()
        db.set_trace_callback(lambda sql: statements.append(sql.split()[0]))
        return db

    with app.app_context():
        with closing(connect()) as db, db:
            db.execute("BEGIN")
            rows = [_insert(db, request_command(command_id=f"{i:032x}"), "COMPLETED") for i in range(256)]
        conflict = dict(rows[0], outcome="FAILED")
        api._history([conflict], SESSION)
        monkeypatch.setattr(api, "_database", traced)
        assert api._history(rows, SESSION) == rows[-30:][::-1]
        assert api._history([conflict, dict(rows[1], outcome="QUEUED")], SESSION) == rows[-30:][::-1]
    assert "SELECT" in statements
    assert not {"UPDATE", "INSERT", "DELETE", "BEGIN"}.intersection(statements)


def test_migration_indexes_all_rows_and_preserves_native_stop_exception(setup_api):
    app, client, _, _, calls, _ = setup_api
    pending = request_command(command_id="c" * 32)
    with closing(_legacy_journal(app)) as db, db:
        _insert(db, pending, "INDETERMINATE")
        for i in range(9999):
            _insert(db, request_command(command_id=f"{i:032x}"), "COMPLETED")
        original = db.execute("SELECT rowid, * FROM commands WHERE id=?", (pending["command_id"],)).fetchone()
    with app.app_context(), closing(api._database()) as db:
        assert db.execute("SELECT count(*) FROM commands").fetchone()[0] == 10000
        assert db.execute("SELECT rowid, id, request, receipt FROM commands WHERE id=?",
                          (pending["command_id"],)).fetchone() == original
        plan = db.execute("EXPLAIN QUERY PLAN " + api.journal.UNRESOLVED, (SESSION,)).fetchall()
        assert any("SEARCH" in step[-1] and "commands_session_outcome" in step[-1] for step in plan)
        assert api.journal.unresolved(db, SESSION)
        assert not api.journal.unresolved(db, "e" * 32)

    assert post(setup_api).json["error"] == "UNRESOLVED_DISPATCH_DO_NOT_RESEND"
    assert calls == []
    display = client.get(ROOT).json
    assert len(display["commands"]) == 30
    assert all(item["outcome"] == "COMPLETED" for item in display["commands"])
    stop = request_command(operation="modulator.general.stop", command_id="d" * 32)
    assert display["capabilities"]["chauffage.start"]["enabled"] is False
    assert display["capabilities"][stop["operation"]]["enabled"] is True
    with app.app_context(), closing(api._database()) as db:
        with pytest.raises(api.journal.DispatchConflict, match="UNRESOLVED_DISPATCH_DO_NOT_RESEND"):
            api.journal.reserve(db, stop, vi_mode=True, read_current=lambda: pytest.fail("unexpected VI read"))
    assert post(setup_api, stop, auth=False).status_code == 401
    assert post(setup_api, dict(stop, expected_revision=6)).json["receipt"]["dispatch_attempted"] is False
    assert post(setup_api, stop).json["receipt"]["outcome"] == "QUEUED"
    assert post(setup_api, stop).json["duplicate"] is True
    assert post(setup_api).status_code == 409
    assert writes(setup_api) == [("command", "ExecuteCommand", stop)]
    with app.app_context():
        api._history([api._receipt(pending, "COMPLETED")], SESSION)
    assert post(setup_api).json["receipt"]["outcome"] == "QUEUED"


@pytest.mark.parametrize("bad_receipt", ["invalid", "{}", '{"outcome": "UNKNOWN_STATUS"}'])
def test_bad_legacy_receipt_rolls_back_migration_without_losing_reservations(setup_api, bad_receipt):
    app = setup_api[0]
    with closing(_legacy_journal(app)) as db, db:
        _insert(db, request_command(), "INDETERMINATE")
        db.execute("INSERT INTO commands (id, request, receipt) VALUES ('broken', ?, ?)",
                   (json.dumps(request_command()), bad_receipt))
    with app.app_context(), pytest.raises(sqlite3.DatabaseError):
        api._database()
    refused = post(setup_api)
    assert refused.status_code == 503 and refused.json["error"] == "COMMAND_JOURNAL_UNAVAILABLE"
    assert setup_api[4] == []
    view = setup_api[1].get(ROOT)
    assert view.status_code == 503 and view.json["execution_allowed"] is False
    with closing(sqlite3.connect(app.config["ELYSE_CONTROL_STATE_DB"])) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (0,)
        assert [row[1] for row in db.execute("PRAGMA table_xinfo(commands)")] == ["id", "request", "receipt"]
        assert db.execute("SELECT count(*) FROM commands").fetchone() == (2,)
    assert not writes(setup_api)


def test_failed_receipt_commit_never_claims_non_dispatch_or_permits_resend(setup_api, monkeypatch):
    def unavailable(db, result):
        raise sqlite3.OperationalError("simulated write failure")

    monkeypatch.setattr(api.journal, "finish_dispatch", unavailable)
    reply = post(setup_api)
    assert reply.status_code == 503 and reply.json["automatic_retry"] is False
    assert "dispatch_attempted" not in reply.json and "receipt" not in reply.json
    duplicate = post(setup_api).json
    assert duplicate["duplicate"] and duplicate["receipt"]["outcome"] == "INDETERMINATE"
    assert post(setup_api, request_command(command_id="c" * 32)).status_code == 409
    assert len(writes(setup_api)) == 1


def test_competing_snapshots_record_both_final_receipts_without_overwriting(setup_api):
    assert post(setup_api).json["receipt"]["outcome"] == "QUEUED"
    path = setup_api[0].config["ELYSE_CONTROL_STATE_DB"]
    barrier = threading.Barrier(2, timeout=5)

    def poll(outcome):
        with closing(api.journal.connect(path)) as db:
            # Force both optimistic reads to observe QUEUED before either commit.
            db.set_trace_callback(lambda sql: barrier.wait() if sql == "BEGIN IMMEDIATE" else None)
            api.journal.history(db, [api._receipt(request_command(), outcome)], SESSION)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(poll, ["COMPLETED", "FAILED"]))
    assert not barrier.broken
    with closing(api.journal.connect(path)) as db:
        saved = db.execute("SELECT outcome FROM commands").fetchone()[0]
        conflicts = db.execute("SELECT outcome FROM command_conflicts").fetchall()
    assert len(conflicts) == 1
    assert {saved, conflicts[0][0]} == {"COMPLETED", "FAILED"}


def test_competing_same_id_reads_overlap_but_only_one_reserves_and_sends(setup_api, monkeypatch):
    app, _, headers, _, _, _ = setup_api
    barrier = threading.Barrier(2, timeout=5)
    read_view = api.read_view

    def simultaneous_read():
        result = read_view()
        barrier.wait()
        return result

    def send():
        return app.test_client().post(ROOT + "/commands", json=request_command(), headers=headers)

    monkeypatch.setattr(api, "read_view", simultaneous_read)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(send) for _ in range(2)]
        replies = [future.result(timeout=10) for future in pending]
    assert [reply.status_code for reply in replies] == [200, 200]
    assert sorted(reply.json["duplicate"] for reply in replies) == [False, True]
    assert writes(setup_api) == [("command", "ExecuteCommand", request_command())]
    assert post(setup_api).json["receipt"]["outcome"] == "QUEUED"


@pytest.mark.parametrize("concurrent", ["pending", "completed", "duplicate_then_read_error"])
def test_reservation_rechecks_fences_after_network_read(setup_api, monkeypatch, concurrent):
    app, _, _, view, _, _ = setup_api
    read_view = api.read_view
    reads = []

    def raced_read():
        current = read_view()
        reads.append(current)
        if len(reads) == 1:
            with closing(sqlite3.connect(app.config["ELYSE_CONTROL_STATE_DB"], timeout=.1)) as db, db:
                if concurrent == "duplicate_then_read_error":
                    _insert(db, request_command(), "INDETERMINATE")
                else:
                    outcome = "INDETERMINATE" if concurrent == "pending" else "COMPLETED"
                    _insert(db, request_command(command_id="c" * 32), outcome)
            if concurrent == "duplicate_then_read_error":
                raise ValueError("unavailable")
            view["runtime"]["state_revision"] += 1
        return current

    monkeypatch.setattr(api, "read_view", raced_read)
    reply = post(setup_api)
    assert writes(setup_api) == []
    if concurrent == "duplicate_then_read_error":
        assert reply.status_code == 200 and reply.json["duplicate"] is True
        assert reply.json["receipt"]["outcome"] == "INDETERMINATE"
    elif concurrent == "pending":
        assert reply.status_code == 409 and reply.json["error"] == "UNRESOLVED_DISPATCH_DO_NOT_RESEND"
    else:
        assert len(reads) == 2
        assert reply.status_code == 409 and reply.json["receipt"]["dispatch_attempted"] is False
