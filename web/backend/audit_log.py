"""Append-only, hash-chained audit journal for authenticated web mutations."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, Optional

from flask import current_app, g, has_request_context, request
from flask_jwt_extended import get_jwt, get_jwt_identity

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_event (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    recorded_at TEXT NOT NULL,
    subject TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    source_ip TEXT,
    method TEXT NOT NULL,
    route_id TEXT,
    path TEXT NOT NULL,
    request_json TEXT,
    status_code INTEGER NOT NULL,
    completed_at TEXT,
    duration_ms REAL,
    outcome TEXT,
    response_json TEXT,
    error_json TEXT,
    device TEXT,
    command TEXT,
    entry_version INTEGER NOT NULL DEFAULT 2,
    previous_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS audit_event_recorded_at_idx
    ON audit_event(recorded_at);
CREATE INDEX IF NOT EXISTS audit_event_subject_idx
    ON audit_event(subject);
"""

_REDACTED_KEYS = {
    "password",
    "password_hash",
    "secret",
    "token",
    "access_token",
    "refresh_token",
    "authorization",
    "credential",
    "credentials",
}
_MAX_TEXT = 32_768
_HEARTBEAT_COMMANDS = frozenset(
    {"heartbeat", "heart_beat", "keepalive", "keep_alive", "ping"}
)
_CRITICAL_ROUTES = {
    "/api/elyse/stop",
    "/api/pump-probe-v0/hardware/initialize", "/api/pump-probe-v0/deinitialize",
    "/api/pump-probe-v0/run", "/api/pump-probe-v0/realtime", "/api/pump-probe-v0/reset",
    "/api/pump-probe-v0/stage/stop", "/api/pump-probe-v0/sample-stage/stop",
    "/api/pump-probe-v0/alignment/settings",
    "/api/pump-probe-vd2/initialize", "/api/pump-probe-vd2/deinitialize",
    "/api/pump-probe-vd2/protocol/start", "/api/pump-probe-vd2/paired/start", "/api/pump-probe-vd2/paired/stop",
    "/api/pump-probe-vd2/paired/measurement/start", "/api/pump-probe-vd2/paired/measurement/confirm",
    "/api/pump-probe-vd2/alignment/start", "/api/pump-probe-vd2/alignment/confirmed-start",
    "/api/pump-probe-vd2/dg645/output", "/api/pump-probe-vd2/parameter/dg645_trigger_source",
    "/api/pump-probe-vd2/parameter/dg645_burst",
    "/api/pump-probe-vd2/live/od-background",
    "/api/pump-probe-vd2/flash-lamp", "/api/pump-probe-vd2/alignment/open-shutters",
    "/api/pump-probe-vd2/arduino/simmer",
    "/api/server/control", "/api/elyse/acquisition/control/commands",
    "/api/device/itest/<path:device_name>/slot/<int:slot_id>/output",
    "/api/device/ds_itest_psu/<path:device_name>/slot/<int:slot_id>/state",
}
_CRITICAL_COMMANDS = {
    "on", "off", "acquire", "acquiresingle", "initialize", "unprepare", "devstart", "devstop",
    "setchannelsstates", "setoutput", "setpower", "setpowerstate", "open", "close",
    "openshutter", "closeshutter", "enableoutput", "disableoutput",
}
_UNATTRIBUTED = "(unattributed)"
_ACTIVITY_FIELDS = {
    "job_id", "run_id", "id", "operation", "status", "phase", "mode", "output_root",
    "save_path", "sample_name", "run_name", "started", "enabled", "running", "run_action",
    "frames_per_his", "pair_limit", "h5_path", "frame_count", "pairs_recorded",
    "success", "attached", "code", "action", "server_name", "device_name", "started_at", "completed_at",
    "stop_reason", "state", "receipt_id", "command_id",
}
_PENDING_STATES = {"queued", "running", "starting", "stopping", "preparing", "processing", "acquiring", "saving"}


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            name = str(key)
            result[name] = (
                "[REDACTED]" if name.lower() in _REDACTED_KEYS else _json_safe(item)
            )
        return result
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _bounded_json(value: Any) -> Optional[str]:
    if value is None:
        return None
    encoded = _canonical(_json_safe(value))
    if len(encoded) > _MAX_TEXT:
        return encoded[:_MAX_TEXT] + "...[TRUNCATED]"
    return encoded


def _is_heartbeat_command(command: Any) -> bool:
    return str(command or "").strip().lower() in _HEARTBEAT_COMMANDS


def _critical_command(command):
    normalized = "".join(char for char in str(command or "").lower() if char.isalnum())
    return normalized in _CRITICAL_COMMANDS or normalized.startswith(
        ("start", "stop", "shutdown", "cancel", "abort", "poweron", "poweroff", "turnon", "turnoff")
    )


class AuditJournal:
    def __init__(self, path: Path):
        self.path = path.resolve()
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(_SCHEMA)

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(str(self.path), timeout=10)
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            with connection:
                yield connection
        finally:
            connection.close()

    def append(self, event: dict[str, Any]) -> None:
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT entry_hash FROM audit_event ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            previous_hash = row[0] if row else "0" * 64
            payload = dict(event)
            payload.setdefault("entry_version", 2)
            payload["previous_hash"] = previous_hash
            entry_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
            connection.execute(
                """
                INSERT INTO audit_event (
                    event_id, recorded_at, subject, roles_json, source_ip,
                    method, route_id, path, request_json, status_code,
                    completed_at, duration_ms, outcome, response_json,
                    error_json, device, command, entry_version,
                    previous_hash, entry_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["event_id"],
                    payload["recorded_at"],
                    payload["subject"],
                    _canonical(payload["roles"]),
                    payload.get("source_ip"),
                    payload["method"],
                    payload.get("route_id"),
                    payload["path"],
                    payload.get("request_json"),
                    payload["status_code"],
                    payload.get("completed_at"),
                    payload.get("duration_ms"),
                    payload.get("outcome"),
                    payload.get("response_json"),
                    payload.get("error_json"),
                    payload.get("device"),
                    payload.get("command"),
                    payload["entry_version"],
                    previous_hash,
                    entry_hash,
                ),
            )

    def recent(self, subject="", day="", before=None, limit=51):
        conditions, values = [], []
        if subject:
            conditions.append("subject = ?")
            values.append(subject)
        if day:
            conditions.append("recorded_at LIKE ?")
            values.append(day + "T%")
        if before is not None:
            conditions.append("sequence < ?")
            values.append(before)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with self._connect() as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(
                "SELECT sequence, recorded_at, subject, method, path, command, status_code, outcome, "
                "request_json, response_json FROM audit_event" + where + " ORDER BY sequence DESC LIMIT ?",
                (*values, limit),
            )]


def _activity_summary(payload, *, nested=True):
    if not isinstance(payload, dict):
        return {}
    summary = {}
    for key in _ACTIVITY_FIELDS & payload.keys():
        value = payload[key]
        if type(value) in {str, int, bool}:
            summary[key] = value[:1024] if isinstance(value, str) else value
    if nested:
        for key in ("job", "paired", "state", "run", "result", "receipt"):
            item = _activity_summary(payload.get(key), nested=False)
            if item:
                summary[key] = item
    return summary


def _browser_activity_route():
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return False
    rule = request.url_rule.rule if request.url_rule else ""
    if rule in _CRITICAL_ROUTES:
        return True
    views = request.view_args or {}
    if rule in {
        "/api/device/<path:device_name>/command/<command_name>",
        "/api/pump-probe-vd2/command/<name>",
        "/api/pump-probe-vd2/runtime/remoteex/<action>",
    }:
        return _critical_command(views.get("command_name") or views.get("name") or views.get("action"))
    return False


def mark_browser_activity(subject, roles=(), payload=None):
    if not (
        current_app.config.get("PYCONLYSE_REQUIRE_WEB_LOGIN")
        and current_app.extensions.get("pyconlyse_audit_journal")
    ):
        return
    views = request.view_args or {}
    summary = _activity_summary(payload)
    command = views.get("command_name") or views.get("name") or views.get("action")
    if command == "set_channels_states" and isinstance(payload, dict):
        states = payload.get("args")
        if isinstance(states, list) and 1 <= len(states) <= 16 and all(type(value) is int and value in (0, 1) for value in states):
            summary["outlet_states"] = states
    g.pyconlyse_browser_activity = True
    g.pyconlyse_audit = {
        "event_id": str(uuid.uuid4()),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "subject": subject,
        "roles": list(roles) if isinstance(roles, (list, tuple)) else [],
        "source_ip": request.remote_addr,
        "method": request.method,
        "route_id": request.endpoint,
        "path": request.path,
        "request_json": _bounded_json(summary or None),
        "device": views.get("device_name"),
        "command": command or summary.get("action") or summary.get("operation"),
    }
    g.pyconlyse_audit_started_monotonic = time.monotonic()


def _background_actor():
    if has_request_context() and getattr(g, "pyconlyse_browser_activity", False):
        event = g.pyconlyse_audit
        return {key: event[key] for key in ("event_id", "subject", "roles", "source_ip")}
    return None


def _write_background(journal, logger, actor, route, state):
    if not actor:
        return
    try:
        status = state.get("status", "")
        now = datetime.now(timezone.utc).isoformat()
        details = _activity_summary(state)
        details["request_event_id"] = actor["event_id"]
        journal.append({
            "event_id": str(uuid.uuid4()),
            "recorded_at": now,
            "completed_at": now,
            "subject": actor["subject"],
            "roles": actor["roles"],
            "source_ip": actor["source_ip"],
            "method": "WORKER",
            "route_id": route,
            "path": route,
            "status_code": 500 if status in {"failed", "fault"} else 200,
            "outcome": status,
            "response_json": _bounded_json(details),
        })
    except Exception:
        logger.exception("Unable to append worker activity")


def capture_background_activity():
    """Return a recorder usable by a worker after the HTTP request is gone."""
    if not has_request_context():
        return None
    journal = current_app.extensions.get("pyconlyse_audit_journal")
    actor = _background_actor()
    if journal is None or actor is None:
        return None
    return partial(_write_background, journal, current_app.logger, actor)


def websocket_browser_actor():
    if not (
        has_request_context()
        and current_app.config.get("PYCONLYSE_REQUIRE_WEB_LOGIN")
        and current_app.extensions.get("pyconlyse_audit_journal")
    ):
        return None, []
    from auth import browser_session
    try:
        claims = browser_session()
        if claims and not claims.get("password_change_required"):
            return get_jwt_identity(), claims.get("roles", [])
    except Exception:
        current_app.logger.exception("Unable to identify WebSocket actor for the activity journal")
    return _UNATTRIBUTED, []


def _configured_journal() -> Optional[AuditJournal]:
    path = os.environ.get("PYCONLYSE_AUDIT_DB_PATH", "").strip()
    if not path:
        return None
    candidate = Path(path)
    if not candidate.is_absolute():
        raise RuntimeError("PYCONLYSE_AUDIT_DB_PATH must be absolute")
    return AuditJournal(candidate)


def install_audit_log(app) -> None:
    """Install response-time mutation logging for authenticated API requests."""
    app.extensions["pyconlyse_audit_journal"] = _configured_journal()

    @app.before_request
    def read_browser_actor():
        if not (
            app.config.get("PYCONLYSE_REQUIRE_WEB_LOGIN")
            and app.extensions["pyconlyse_audit_journal"]
            and _browser_activity_route()
        ):
            return
        from auth import browser_session
        try:
            claims = browser_session()
            identified = claims and not claims.get("password_change_required")
            subject = get_jwt_identity() if identified else _UNATTRIBUTED
            payload = request.get_json(silent=True) if request.is_json else None
            if request.blueprint == "acq_control_api":
                operation = payload.get("operation") if isinstance(payload, dict) else None
                if not isinstance(operation, str) or not operation.endswith((".start", ".stop", ".on", ".off")):
                    return
            mark_browser_activity(subject, claims.get("roles") if identified else (), payload)
        except Exception:
            app.logger.exception("Unable to identify actor for the activity journal")

    @app.after_request
    def write_authenticated_mutation_audit(response):
        context = getattr(g, "pyconlyse_audit", None)
        journal = current_app.extensions.get("pyconlyse_audit_journal")
        if context is None or journal is None:
            return response
        event = dict(context)
        event["status_code"] = int(response.status_code)
        event["completed_at"] = datetime.now(timezone.utc).isoformat()
        started = getattr(g, "pyconlyse_audit_started_monotonic", None)
        event["duration_ms"] = (
            round((time.monotonic() - started) * 1000.0, 3)
            if isinstance(started, (int, float))
            else None
        )
        try:
            payload = response.get_json(silent=True) if response.is_json else None
            failed = response.status_code >= 400 or (isinstance(payload, dict) and payload.get("success") is False)
            if getattr(g, "pyconlyse_browser_activity", False):
                summary = _activity_summary(payload)
                pending = summary.get("status") in _PENDING_STATES or any(
                    isinstance(item, dict) and item.get("status") in _PENDING_STATES
                    for item in summary.values()
                ) or summary.get("started") is True
                event["response_json"] = _bounded_json(summary or None)
                event["error_json"] = None
                event["outcome"] = "error" if failed else ("accepted" if pending or response.status_code == 202 else "success")
            else:
                event["response_json"] = _bounded_json(payload)
                event["error_json"] = event["response_json"] if failed else None
                event["outcome"] = "error" if failed else "success"
            journal.append(event)
        except Exception:
            current_app.logger.exception("Unable to append audit event")
        return response


def mark_authenticated_mutation() -> None:
    """Capture immutable request details after JWT and CSRF verification."""
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    if getattr(g, "pyconlyse_browser_activity", False):
        return
    payload = request.get_json(silent=True)
    request_json = _bounded_json(payload)
    roles = get_jwt().get("roles", [])
    if not isinstance(roles, list):
        roles = []
    g.pyconlyse_audit = {
        "event_id": str(uuid.uuid4()),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "subject": str(get_jwt_identity()),
        "roles": [str(role) for role in roles],
        "source_ip": request.remote_addr,
        "method": request.method,
        "route_id": request.endpoint,
        "path": request.path,
        "request_json": request_json,
        "device": str(payload.get("device")) if isinstance(payload, dict) and payload.get("device") is not None else None,
        "command": str(payload.get("command")) if isinstance(payload, dict) and payload.get("command") is not None else None,
    }
    g.pyconlyse_audit_started_monotonic = time.monotonic()


def record_websocket_mutation(
    *,
    subject: str,
    roles,
    device: str,
    command: str,
    args: Any,
    status_code: int,
    result: Any = None,
    error: Any = None,
    started_monotonic: Optional[float] = None,
) -> None:
    """Append the outcome of one authenticated WebSocket hardware command."""
    if _is_heartbeat_command(command):
        return
    journal = current_app.extensions.get("pyconlyse_audit_journal")
    if journal is None or not subject:
        return
    if current_app.config.get("PYCONLYSE_REQUIRE_WEB_LOGIN"):
        if not _critical_command(command):
            return
        args = result = error = None
    payload = _bounded_json({"device": device, "command": command, "args": args})
    completed_at = datetime.now(timezone.utc).isoformat()
    try:
        journal.append(
            {
                "event_id": str(uuid.uuid4()),
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "subject": str(subject),
                "roles": (
                    [str(role) for role in roles] if isinstance(roles, list) else []
                ),
                "source_ip": request.remote_addr,
                "method": "WEBSOCKET",
                "route_id": "websocket.execute_command",
                "path": f"{device}/{command}",
                "request_json": payload,
                "status_code": int(status_code),
                "completed_at": completed_at,
                "duration_ms": (
                    round((time.monotonic() - started_monotonic) * 1000.0, 3)
                    if isinstance(started_monotonic, (int, float))
                    else None
                ),
                "outcome": "success" if int(status_code) < 400 else "error",
                "response_json": _bounded_json(result),
                "error_json": _bounded_json(error),
                "device": str(device),
                "command": str(command),
            }
        )
    except Exception:
        current_app.logger.exception("Unable to append WebSocket audit event")
