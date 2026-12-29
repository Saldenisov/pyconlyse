"""SQLite dispatch reservations and monotone, correlated command receipts."""

import json
import sqlite3
from pathlib import Path


TERMINAL = ("COMPLETED", "FAILED", "REJECTED", "INTERRUPTED", "DISPATCHED")
REPORTED = ("QUEUED", "EXECUTING") + TERMINAL
OUTCOMES = REPORTED + ("INDETERMINATE",)
UNRESOLVED = "SELECT 1 FROM commands WHERE session_id=? AND outcome='INDETERMINATE' LIMIT 1"


class DispatchConflict(Exception):
    """The ID or session already has a durable dispatch fence."""


class PreDispatchRejected(Exception):
    """A fresh intent was refused before its first reservation."""


def _version(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, 1):
        raise sqlite3.DatabaseError("Unsupported command journal schema")
    return version


def _upgrade(db):
    # One writer builds the index over existing JSON without rewriting requests,
    # receipts or rowids. Generated columns stay in sync even for legacy writers.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if _version(db) == 1:
            return
        db.execute("CREATE TABLE IF NOT EXISTS commands "
                   "(id TEXT PRIMARY KEY, request TEXT NOT NULL, receipt TEXT NOT NULL)")
        db.execute("ALTER TABLE commands ADD COLUMN session_id TEXT "
                   "GENERATED ALWAYS AS (json_extract(request, '$.session_id')) VIRTUAL NOT NULL")
        db.execute("ALTER TABLE commands ADD COLUMN outcome TEXT "
                   "GENERATED ALWAYS AS (json_extract(receipt, '$.outcome')) VIRTUAL NOT NULL "
                   f"CHECK (outcome IN {OUTCOMES})")
        db.execute("CREATE INDEX commands_session_outcome ON commands(session_id, outcome)")
        db.execute("""CREATE TABLE command_conflicts (
            id TEXT NOT NULL, outcome TEXT NOT NULL, receipt TEXT NOT NULL, source TEXT NOT NULL,
            observed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (id, outcome))""")
        db.execute("PRAGMA user_version=1")


def connect(path):
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise sqlite3.OperationalError("Cannot open command journal directory") from error
    db = sqlite3.connect(path, timeout=3, isolation_level=None)
    try:
        db.execute("PRAGMA synchronous=FULL")
        if _version(db) == 0:
            _upgrade(db)
        return db
    except Exception:
        db.close()
        raise


def receipt(command, outcome, **extra):
    return dict(command_id=command["command_id"], session_id=command["session_id"], operation=command["operation"],
                outcome=outcome, hardware_acknowledged=False, automatic_retry=False, **extra)


def unresolved(db, session):
    return db.execute(UNRESOLVED, (session,)).fetchone() is not None


def reserve(db, command, *, vi_mode, read_current):
    """Return (duplicate receipt, None) or (None, checked transport and view)."""
    encoded = json.dumps(command, sort_keys=True, separators=(",", ":"))
    key = command["command_id"]
    native_stop = not vi_mode and command["operation"] == "modulator.general.stop"

    def check():
        row = db.execute("SELECT request, receipt FROM commands WHERE id=?", (key,)).fetchone()
        if row:
            if row[0] != encoded:
                raise DispatchConflict("COMMAND_ID_REUSED_WITH_DIFFERENT_REQUEST")
            return json.loads(row[1])
        if not native_stop and unresolved(db, command["session_id"]):
            raise DispatchConflict("UNRESOLVED_DISPATCH_DO_NOT_RESEND")

    # Reservations are append-only. A new one during the network read can
    # invalidate its view even if that other command has already completed.
    # Refresh the view once in that case. No command has been sent yet.
    for _ in range(2):
        with db:
            db.execute("BEGIN")
            latest = db.execute("SELECT max(rowid) FROM commands").fetchone()
            previous = check()
        if previous is not None:
            return previous, None
        try:
            current = read_current()
        except Exception as error:
            # A competing request may have reserved this ID during the read.
            with db:
                db.execute("BEGIN")
                previous = check()
            if previous is not None:
                return previous, None
            raise PreDispatchRejected(str(error)[:300]) from error
        with db:
            db.execute("BEGIN IMMEDIATE")
            previous = check()
            if previous is not None:
                return previous, None
            if db.execute("SELECT max(rowid) FROM commands").fetchone() != latest:
                continue
            pending = receipt(command, "INDETERMINATE",
                              error="Dispatch reserved; check XP receipt, never retry automatically")
            db.execute("INSERT INTO commands (id, request, receipt) VALUES (?,?,?)",
                       (key, encoded, json.dumps(pending)))
            return None, current
    raise PreDispatchRejected("Command history changed; refresh and confirm again")


def _transition(old, new):
    if old in TERMINAL:
        return "conflict" if new in TERMINAL and new != old else None
    if old == "INDETERMINATE" or new in TERMINAL or (old, new) == ("QUEUED", "EXECUTING"):
        return "advance"
    return None


def _merge(db, result, source):
    """Read and transition under the caller's BEGIN IMMEDIATE on both paths."""
    key = result["command_id"]
    row = db.execute("SELECT request, receipt FROM commands WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("Missing command reservation")
    command, saved = map(json.loads, row)
    if any(result.get(name) != command[name] for name in ("command_id", "session_id", "operation")):
        return saved
    new = result["outcome"]
    action = _transition(saved["outcome"], new)
    if not action:
        return saved
    error = result.get("error") or result.get("native_error") or ""
    candidate = receipt(command, new, error=str(error)[:300])
    if source == "dispatch" and new == "REJECTED" and result.get("dispatch_attempted") is False:
        candidate["dispatch_attempted"] = False
    if action == "conflict":
        # Preserve the first final result. Retain the first contradictory
        # receipt per outcome, without storing raw transport payloads.
        db.execute("INSERT OR IGNORE INTO command_conflicts (id, outcome, receipt, source) VALUES (?,?,?,?)",
                   (key, new, json.dumps(candidate), source))
        return saved
    if candidate != saved:
        db.execute("UPDATE commands SET receipt=? WHERE id=?", (json.dumps(candidate), key))
    return candidate


def finish_dispatch(db, result):
    with db:
        db.execute("BEGIN IMMEDIATE")
        return _merge(db, result, "dispatch")


def _pending(db, known, item):
    key, outcome = item["command_id"], item["outcome"]
    if key not in known:
        return False
    action = _transition(known[key], outcome)
    if action == "conflict":
        return db.execute("SELECT 1 FROM command_conflicts WHERE id=? AND outcome=?",
                          (key, outcome)).fetchone() is None
    return action == "advance"


def history(db, results, session):
    # Discard unchanged snapshots before taking a writer lock. Re-read each
    # potential change under that lock so a concurrent poll/POST always wins
    # over a stale snapshot. Chunk the IN list below SQLite's variable limit.
    incoming = [item for item in results if isinstance(item, dict)
                and isinstance(item.get("command_id"), str) and item.get("session_id") == session
                and item.get("hardware_acknowledged") is False and item.get("outcome") in REPORTED]
    for start in range(0, len(incoming), 500):
        batch = incoming[start:start + 500]
        keys = [item["command_id"] for item in batch]
        placeholders = ",".join("?" for _ in keys)
        known = dict(db.execute(f"SELECT id, outcome FROM commands WHERE id IN ({placeholders})", keys))
        changed = [item for item in batch if _pending(db, known, item)]
        if changed:
            with db:
                db.execute("BEGIN IMMEDIATE")
                for item in changed:
                    _merge(db, item, "snapshot")
    return [json.loads(row[0]) for row in db.execute("SELECT receipt FROM commands ORDER BY rowid DESC LIMIT 30")]
