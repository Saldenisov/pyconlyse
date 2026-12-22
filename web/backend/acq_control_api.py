"""Named web commands -> fixed Tango facade -> XP owner. No direct XP/NI I/O.

The durable dispatch fence is committed before Tango I/O. An uncertain result
is never retried automatically, including after a page/server restart.
"""
import json
import copy
import math
import os
import sqlite3
import time
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from flask_jwt_extended.exceptions import JWTExtendedException
from jwt.exceptions import PyJWTError
from werkzeug.exceptions import RequestEntityTooLarge

import tango_gateway
from auth import browser_session
from legacy.xp_acq_control.elyse_agent.command_protocol import (MAX_COMMAND_BYTES, OPERATIONS,
                                                               validate_request, strict_json)
from legacy.xp_acq_control.elyse_agent.runtime_identity import valid_hex
from mutation_auth import install_mutation_auth, mutation_auth_required
from hardware_authorization import (AuthorizationError, Operation, authorize_runtime_operation,
                                    authorization_required as hardware_approval_required)
from acq_local_console import LocalConsoleError, local_subject, issue_approval, consume_approval
from acq_contract import DEVICE, SOURCE_MODES, topology
from supervision_vi_command_client import HOST as SUPERVISION_VI_HOST, SupervisionVICommandClient
from supervision_vi_access import AccessError, remote_origin_scope, remote_subject
from legacy.xp_acq_control.elyse_agent.supervision_vi_catalog import (
    COMMANDS as VI_COMMANDS, validate_request as validate_vi_request)

MAX_BYTES = 2 * 1024 * 1024
SUPERVISION_OPERATORS = frozenset({"admin", "jplarbre", "saldenisov"})
SUPERVISION_ACCESS_REQUIRED = "SUPERVISION_OPERATOR_REQUIRED"
SUPERVISION_INTENT_HEADER = "X-PYCONLYSE-SUPERVISION-INTENT"
api = Blueprint("acq_control_api", __name__, url_prefix="/api/elyse/acquisition/control")


@api.before_request
def bound_command_body():
    if request.method == "POST":
        # Set the limit before the JWT audit hook reads or caches the JSON.
        limit = request.max_content_length
        request.max_content_length = min(limit, MAX_COMMAND_BYTES) if limit is not None else MAX_COMMAND_BYTES
        if request.content_length and request.content_length > request.max_content_length:
            raise RequestEntityTooLarge()


@api.errorhandler(RequestEntityTooLarge)
def oversized_command(_error):
    return jsonify(error="Bounded command JSON required", dispatch_attempted=False), 413


install_mutation_auth(api, protected_get_endpoints=("get_control",))


def _local_settings():
    names = ("ACQ_LOCAL_CONSOLE_ORIGIN", "ACQ_LOCAL_CONSOLE_KEY_FILE", "ACQ_LOCAL_CONSOLE_DB_FILE")
    value = {name: current_app.config.get(name, os.environ.get(name)) for name in names}
    enabled = current_app.config.get("ACQ_LOCAL_CONSOLE_ENABLED", os.environ.get("ACQ_LOCAL_CONSOLE_ENABLED", "false"))
    value["ACQ_LOCAL_CONSOLE_ENABLED"] = enabled is True or (type(enabled) is str and enabled.lower() == "true")
    value["ACQ_LOCAL_CONSOLE_TTL_SECONDS"] = 30
    return value


def _local_subject(read_only=False):
    return local_subject(request, _local_settings(), mutation_auth_required() or hardware_approval_required(),
                         require_origin=not read_only)


def _uses_supervision_vi():
    mode = current_app.config.get("ELYSE_COMMAND_BACKEND",
                                  os.environ.get("ELYSE_COMMAND_BACKEND", "PYTHON_NATIVE"))
    if mode not in ("PYTHON_NATIVE", "LABVIEW_VI"):
        raise ValueError("Unknown ELYSE command backend")
    return mode == "LABVIEW_VI"


def _setting(name):
    return current_app.config.get(name, os.environ.get(name))


def _supervision_context(read_only=False):
    proxy = _setting("ELYSE_SUPERVISION_VI_TRUST_LOOPBACK_TLS_PROXY")
    try:
        remote = remote_origin_scope(request, _setting("ELYSE_SUPERVISION_VI_REMOTE_ORIGIN"),
                                     lab_network=_setting("ELYSE_SUPERVISION_VI_LAB_NETWORK"),
                                     allow_loopback_proxy=proxy is True or proxy == "true",
                                     read_only=read_only)
    except AccessError as error:
        if error.code == "SUPERVISION_REMOTE_ORIGIN_INVALID" and _local_subject(read_only=read_only):
            return "local"
        raise
    return remote or ("local" if _local_subject(read_only=read_only) else None)


def _supervision_session(context):
    claims = browser_session() if context else None
    if claims and not claims.get("password_change_required") and get_jwt_identity() in SUPERVISION_OPERATORS:
        return claims
    return None


def _vi_approval_subject(context, session):
    if session and not hardware_approval_required():
        return remote_subject(f"{context}:{session['jti']}")
    return None


def _validate_command(value):
    return validate_vi_request(value) if _uses_supervision_vi() else validate_request(value)


def _approval_target(operation):
    if _uses_supervision_vi():
        return SUPERVISION_VI_HOST, "supervision.vi.command." + operation, "SignalValueChange"
    return DEVICE, "acquisition.command." + operation, "ExecuteCommand"


def _approval_intent(command):
    device, route, unused = _approval_target(command["operation"])
    return dict(operation=command["operation"], value=command["value"], session_id=command["session_id"],
                expected_revision=command["expected_revision"], device=device, method="POST", route=route)


def _check_current_command(command, view):
    runtime = view["runtime"]
    if runtime["session_id"] != command["session_id"] or runtime["state_revision"] != command["expected_revision"]:
        raise ValueError("Observed XP session/revision changed; refresh and confirm again")
    capability = runtime["control"]["capabilities"].get(command["operation"], {})
    if view.get("source") == "supervision_vi_command_bridge":
        if (view.get("commands_enabled") is not True
                or capability.get("enabled") is not True):
            raise ValueError(capability.get("reason") or "LABVIEW_VI_COMMAND_DISABLED")
        return
    if (view.get("commands_enabled") is not True or runtime["control"]["enabled"] is not True
            or runtime.get("remote_setpoints_enabled") is not True
            or runtime.get("telemetry_delivery", {}).get("source_mode") != "PYTHON_NATIVE"
            or capability.get("enabled") is not True):
        raise ValueError(capability.get("reason") or "COMMANDS_DISABLED")


def _json(raw):
    if not isinstance(raw, str) or not 0 < len(raw.encode("utf-8")) <= MAX_BYTES:
        raise ValueError("Bounded Tango control JSON required")
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError("Duplicate Tango field")
            value[key] = item
        return value
    def nonfinite(value):
        raise ValueError("Nonfinite Tango data")
    value = json.loads(raw, object_pairs_hook=pairs, parse_constant=nonfinite)
    json.dumps(value, allow_nan=False)
    return value


def read_view(allow_labview=False):
    if _uses_supervision_vi():
        keys = []
        for setting in ("ELYSE_SUPERVISION_VI_READ_KEY_FILE", "ELYSE_SUPERVISION_VI_COMMAND_KEY_FILE"):
            path = current_app.config.get(setting, os.environ.get(setting))
            if not path or not Path(path).is_absolute():
                raise ValueError("Absolute SuperVision key file paths required")
            with open(path, "rb") as stream:
                key = stream.read(4097).strip()
            if not 32 <= len(key) <= 4096:
                raise ValueError("Invalid SuperVision key file")
            keys.append(key)
        client = SupervisionVICommandClient(*keys)
        runtime = client.read()
        return client, {"source": "supervision_vi_command_bridge", "runtime": runtime,
                        "commands_enabled": runtime["control"]["enabled"]}
    proxy = tango_gateway.create_device_proxy(DEVICE)
    proxy.set_timeout_millis(2500)
    attr = proxy.read_attribute("runtime_json")
    if attr.has_failed:
        raise ValueError("Control telemetry unavailable")
    view = _json(attr.value)
    if allow_labview and view.get("source") == "labview_receive_only" and view.get("commands_enabled") is False:
        return proxy, view
    age = view.get("bridge_age_seconds")
    runtime = view.get("runtime")
    if (view.get("source") != "xp_python_acquisition_control" or view.get("bridge_error")
            or type(age) not in (float, int) or not math.isfinite(age) or not 0 <= age < 2
            or not isinstance(runtime, dict)
            or runtime.get("server_variant") != "acquisition_control_vnext"
            or runtime.get("runtime_protocol_version") != 2
            or runtime.get("control_policy_version") != 2
            or runtime.get("auto_initialize") is not False
            or runtime.get("remote_initialization_enabled") is not False
            or not valid_hex(runtime.get("session_id"), 32) or not valid_hex(runtime.get("build_id"), 64)
            or type(runtime.get("state_revision")) is not int or not 0 <= runtime["state_revision"] <= 2**53-1):
        raise ValueError("Current Python control runtime required; LabVIEW fallback forbidden")
    control = runtime.get("control", {})
    capabilities = control.get("capabilities")
    if (control.get("protocol_version") != 1 or type(capabilities) is not dict
            or set(capabilities) != set(OPERATIONS) or type(control.get("enabled")) is not bool
            or type(view.get("commands_enabled")) is not bool):
        raise ValueError("Updated named capability contract required")
    for item in capabilities.values():
        if (type(item) is not dict or set(item) != {"enabled", "reason"}
                or type(item["enabled"]) is not bool or not isinstance(item["reason"], str)
                or len(item["reason"]) > 300):
            raise ValueError("Invalid named capability")
    return proxy, view


def _database():
    path = current_app.config.get("ELYSE_CONTROL_STATE_DB", str(Path(current_app.instance_path) / "acq_control.sqlite3"))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=3, isolation_level=None)
    db.execute("PRAGMA synchronous=FULL")
    db.execute("CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, request TEXT NOT NULL, receipt TEXT NOT NULL)")
    return db


def _receipt(command, outcome, **extra):
    return dict(command_id=command["command_id"], session_id=command["session_id"], operation=command["operation"],
                outcome=outcome, hardware_acknowledged=False, automatic_retry=False, **extra)


def hardware_intent(command):
    """Bind manual approval to the exact actuator intent and observed boot.

    The random command ID is an at-most-once correlation token, not an extra
    actuator parameter. The separate approval nonce is consumed once before
    any command journal or Tango access. This does not authenticate arbitrary
    direct Tango callers: that existing transport requires a trusted ACL.
    """
    device, route, destination = _approval_target(command["operation"])
    return Operation(method='POST', route_id=route,
        action='execute', targets=({'device': device, 'command': destination},),
        args={key: command[key] for key in ('operation', 'value', 'session_id', 'expected_revision')})


def _history(results=(), session=None):
    db = _database()
    try:
        # Only exact receipts for a locally dispatched intent may update it.
        for result in results:
            if not isinstance(result, dict) or result.get("session_id") != session:
                continue
            row = db.execute("SELECT request FROM commands WHERE id=?", (result.get("command_id"),)).fetchone()
            if row:
                command = json.loads(row[0])
                if (result.get("session_id") == command["session_id"] and result.get("operation") == command["operation"]
                        and result.get("hardware_acknowledged") is False and result.get("outcome") in
                        ("QUEUED", "EXECUTING", "COMPLETED", "FAILED", "REJECTED", "INTERRUPTED", "DISPATCHED")):
                    error = result.get("error") or result.get("native_error") or ""
                    safe = _receipt(command, result["outcome"], error=str(error)[:300])
                    db.execute("UPDATE commands SET receipt=? WHERE id=?", (json.dumps(safe), command["command_id"]))
        return [json.loads(row[0]) for row in db.execute("SELECT receipt FROM commands ORDER BY rowid DESC LIMIT 30")]
    finally:
        db.close()


def public_view(view):
    runtime = view["runtime"]
    vi_mode = view.get("source") == "supervision_vi_command_bridge"
    source_mode = runtime.get("telemetry_delivery", {}).get("source_mode")
    if source_mode not in SOURCE_MODES:
        source_mode = "UNKNOWN"
    if vi_mode:
        source_mode = "LABVIEW_VI"
    history = _history(runtime["control"].get("results", []), runtime["session_id"])
    unknown = any(item["session_id"] == runtime["session_id"] and item["outcome"] == "INDETERMINATE" for item in history)
    enabled = (view.get("commands_enabled") is True and runtime["control"]["enabled"] is True
               and (vi_mode or (runtime.get("remote_setpoints_enabled") is True and source_mode == "PYTHON_NATIVE")))
    inactive = "VI_COMMAND_SOURCE_NOT_ACTIVE" if vi_mode else "PYTHON_CONTROL_SOURCE_NOT_ACTIVE"
    capabilities = {name: dict(enabled=enabled and item["enabled"],
                              reason=item["reason"] or ("" if enabled else inactive))
                    for name, item in runtime["control"]["capabilities"].items()}
    if vi_mode:
        for name, item in capabilities.items():
            spec = VI_COMMANDS[name]
            item.update(group=spec['group'], page=spec['control'], field=spec['field'],
                        configured=runtime['control']['capabilities'][name].get('configured', False),
                        takes_value=spec['mode'] == 'set', value_kind=spec['kind'])
    if unknown:
        for name, capability in capabilities.items():
            if vi_mode or name != "modulator.general.stop":
                capability.update(enabled=False, reason="UNRESOLVED_DISPATCH_DO_NOT_RESEND")
    cooling = copy.deepcopy(runtime.get("cooling_safety", {}))
    bridge_age = view.get("bridge_age_seconds", 0.)
    if type(bridge_age) in (int, float) and math.isfinite(bridge_age) and bridge_age >= 0:
        for item in [cooling] + cooling.get("circuits", []) + cooling.get("confirmation_candidates", []):
            remaining = item.get("remaining_seconds")
            if type(remaining) in (int, float):
                item["remaining_seconds"] = max(0, remaining - bridge_age)
        if cooling.get("policy_version") == 2:
            cooling["confirmation_candidates"] = [row for row in cooling.get("confirmation_candidates", [])
                if type(row.get("remaining_seconds")) in (int, float) and row["remaining_seconds"] > 0]
            cooling["confirmation_required"] = bool(cooling["confirmation_candidates"]
                and cooling.get("stop_state") == "NONE")
            name = "cooling.confirm_circulation"
            reason = "" if cooling["confirmation_required"] else "NO_UNEXPIRED_CIRCULATION_CONFIRMATION"
            cache_age = runtime.get("application_view_age_seconds")
            if type(cache_age) in (int, float) and cache_age + bridge_age >= 2:
                reason = "APPLICATION_METADATA_NOT_CURRENT"
            if runtime.get("state") == "FAULT":
                diagnostic = runtime.get("fault_diagnostic_measurement") or {}
                diagnostic_age = diagnostic.get("age_seconds")
                if (diagnostic.get("current") is not True or type(diagnostic_age) not in (int, float)
                        or diagnostic_age + bridge_age >= 2):
                    reason = "FRESH_FAULT_DIAGNOSTIC_INPUTS_REQUIRED"
            if name in capabilities and reason:
                capabilities[name] = dict(enabled=False, reason=reason)
    return dict(schema_version=1, mode="XP_CONTROL", device=SUPERVISION_VI_HOST if vi_mode else DEVICE,
                source_selected=vi_mode or source_mode == "PYTHON_NATIVE", source_mode=source_mode,
                topology=dict(supervision_host=SUPERVISION_VI_HOST,
                              telemetry_and_commands_same_device=False,
                              remote_initialization_enabled=False) if vi_mode else topology(),
                execution_allowed=any(item["enabled"] for item in capabilities.values()),
                session_id=runtime["session_id"], revision=runtime["state_revision"], build_id=runtime["build_id"],
                state=runtime["state"], quality=view.get("quality"), capabilities=capabilities,
                startup_phase=runtime.get("startup_phase"), current_operation=runtime.get("current_operation"),
                operator_supervised_test=runtime.get("operator_supervised_test") is True,
                operator_test_admission=runtime.get("operator_test_admission"),
                approval_mode="LOCAL_CONSOLE" if not vi_mode and _local_subject(read_only=True) else "JWT_APPROVAL",
                general_cooling_ready=runtime.get("general_cooling_ready") is True,
                cooling_safety=cooling,
                synchronization=runtime.get("counter_timing_state", {}),
                commands=history,
                physical_acknowledgement=False, automatic_retry=False)


@api.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@api.get("")
def get_control():
    try:
        unused, view = read_view(allow_labview=True)
        if view.get("source") == "labview_receive_only":
            return jsonify(schema_version=1, mode="LABVIEW_READ_ONLY", execution_allowed=False,
                           source_selected=False, source_mode="LABVIEW_BRIDGE", topology=topology(),
                           state="DISABLED", capabilities={}, commands=_history())
        public = public_view(view)
        if view.get("source") == "supervision_vi_command_bridge":
            try:
                context = _supervision_context(read_only=True)
            except (AccessError, LocalConsoleError):
                context = None
            session = _supervision_session(context)
            unlocked = session is not None
            public["supervision_access"] = dict(available=context is not None, unlocked=unlocked)
            if _vi_approval_subject(context, session):
                public["approval_mode"] = "LOCAL_CONSOLE"
                public["supervision_access"]["inline_approval"] = True
            if not unlocked:
                public["execution_allowed"] = False
                for item in public["capabilities"].values():
                    item.update(enabled=False, reason=SUPERVISION_ACCESS_REQUIRED)
        return jsonify(public)
    except Exception as error:
        current_app.logger.warning("ACQ control read unavailable: %s", type(error).__name__)
        return jsonify(schema_version=1, mode="XP_CONTROL", execution_allowed=False,
                       source_selected=False, state="UNAVAILABLE", capabilities={},
                       source_mode="UNKNOWN", topology=topology(),
                       commands=_history(), error="Device Server Python Acquisition indisponible."), 503


@api.post("/approvals")
def local_approval():
    """Confirm a console intent against current state; never dispatches."""
    try:
        vi_mode = _uses_supervision_vi()
        context = _supervision_context() if vi_mode else None
        session = _supervision_session(context)
        if vi_mode and session is None:
            return jsonify(error=SUPERVISION_ACCESS_REQUIRED, dispatch_attempted=False), 403
        subject = _vi_approval_subject(context, session) if vi_mode else _local_subject()
        if subject is None:
            return jsonify(error="Explicit local console approval mode required"), 403
        if request.mimetype != "application/json":
            return jsonify(error="application/json required"), 415
        command = _validate_command(strict_json(request.get_data(cache=True)))
        unused, view = read_view()
        _check_current_command(command, view)
        nonce = issue_approval(_approval_intent(command), subject, _local_settings(),
                               supervision_remote=vi_mode)
        return jsonify(schema_version=1, nonce=nonce, expires_in_seconds=30,
                       dispatch_attempted=False, hardware_writes=False)
    except LocalConsoleError as error:
        return jsonify(error=error.message, code=error.code, dispatch_attempted=False), error.status_code
    except AccessError as error:
        return jsonify(error=error.code, dispatch_attempted=False), error.status
    except RequestEntityTooLarge:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError) as error:
        return jsonify(error=str(error)[:300], dispatch_attempted=False), 409
    except Exception:
        current_app.logger.warning("Local console approval unavailable")
        return jsonify(error="Local console approval unavailable", dispatch_attempted=False), 503


@api.post("/commands")
def post_command():
    # Live machine commands require authentication even on a development LAN.
    started = time.perf_counter()
    try:
        vi_mode = _uses_supervision_vi()
        context = _supervision_context() if vi_mode else None
        session = _supervision_session(context)
        subject = _vi_approval_subject(context, session) if vi_mode else _local_subject()
        if not vi_mode and subject is None:
            verify_jwt_in_request()
    except LocalConsoleError as error:
        return jsonify(error=error.message, code=error.code), error.status_code
    except AccessError as error:
        return jsonify(error=error.code, dispatch_attempted=False), error.status
    except (JWTExtendedException, PyJWTError):
        return jsonify(error="Authentification requise pour commander Acquisition."), 401
    if request.mimetype != "application/json":
        return jsonify(error="application/json required"), 415
    try:
        command = _validate_command(strict_json(request.get_data(cache=True)))
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError) as error:
        return jsonify(error=str(error)), 400
    if vi_mode and session is None:
        error = SUPERVISION_ACCESS_REQUIRED
        return jsonify(schema_version=1, error=error,
                       receipt=_receipt(command, "REJECTED", dispatch_attempted=False, error=error)), 403
    try:
        nonce = request.headers.get('X-PYCONLYSE-HARDWARE-APPROVAL')
        inline = request.headers.get(SUPERVISION_INTENT_HEADER)
        if inline is not None:
            if inline != "confirm" or not vi_mode or subject is None or nonce is not None:
                raise LocalConsoleError(403, "supervision_inline_approval_forbidden",
                                        "Authenticated SuperVision intent required")
            # The explicit click and the connection-bound approval travel in
            # one request. The current VI is checked before reserving dispatch.
            nonce = issue_approval(_approval_intent(command), subject, _local_settings(),
                                   supervision_remote=True)
        if subject is not None:
            consume_approval(_approval_intent(command), subject, nonce, _local_settings(),
                             supervision_remote=vi_mode)
        else:
            authorize_runtime_operation(hardware_intent(command), nonce, required=True)
    except ValueError as error:
        return jsonify(error=str(error)[:300], dispatch_attempted=False), 503
    except (AuthorizationError, LocalConsoleError) as error:
        # This validated, correlated attempt has not reached the command DB
        # or Tango. A caller may clear only its newly reserved local intent;
        # a lost transport reply or unrelated old intent remains unknown.
        return jsonify(schema_version=1, error=error.message, code=error.code,
            automatic_retry=False, receipt=_receipt(command, 'REJECTED',
                dispatch_attempted=False, error=error.message)), error.status_code
    return dispatch_authorized_command(command, started)


def dispatch_authorized_command(command, started=None):
    """Dispatch an already authorized intent using the durable command journal."""
    authorized = time.perf_counter()
    started = authorized if started is None else started
    vi_mode = _uses_supervision_vi()
    encoded = json.dumps(command, sort_keys=True, separators=(",", ":"))
    db = _database()
    try:
        # Durable at-most-once *dispatch*: never reissue an unknown attempt.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT request,receipt FROM commands WHERE id=?", (command["command_id"],)).fetchone()
        if row:
            db.execute("COMMIT")
            if row[0] != encoded:
                return jsonify(error="COMMAND_ID_REUSED_WITH_DIFFERENT_REQUEST"), 409
            return jsonify(schema_version=1, receipt=json.loads(row[1]), duplicate=True)
        if _uses_supervision_vi() or command["operation"] != "modulator.general.stop":
            for previous, receipt in db.execute("SELECT request,receipt FROM commands"):
                if (json.loads(previous)["session_id"] == command["session_id"]
                        and json.loads(receipt)["outcome"] == "INDETERMINATE"):
                    db.execute("ROLLBACK")
                    return jsonify(error="UNRESOLVED_DISPATCH_DO_NOT_RESEND"), 409
        try:
            proxy, view = read_view()
            runtime = view["runtime"]
            _check_current_command(command, view)
        except Exception as error:
            db.execute("ROLLBACK")
            # Fresh first-attempt ID, no reservation/ExecuteCommand yet.
            # A source/boot/capability change is a refusal, not an unknown
            # actuation result. Existing-ID branches above never use this.
            message = str(error)[:300]
            return jsonify(schema_version=1, error=message,
                code="acquisition_pre_dispatch_rejected", automatic_retry=False,
                receipt=_receipt(command, "REJECTED", dispatch_attempted=False, error=message)), 409
        receipt = _receipt(command, "INDETERMINATE", error="Dispatch reserved; check XP receipt, never retry automatically")
        db.execute("INSERT INTO commands VALUES (?,?,?)", (command["command_id"], encoded, json.dumps(receipt)))
        db.execute("COMMIT")
        reserved = time.perf_counter()
        try:
            if view.get("source") == "supervision_vi_command_bridge":
                result = proxy.submit(command, runtime)
            else:
                proxy.set_timeout_millis(5000)
                result = _json(proxy.command_inout("ExecuteCommand", json.dumps(command)))
            if (any(result.get(key) != command[key] for key in ("command_id", "session_id", "operation"))
                    or result.get("hardware_acknowledged") is not False or result.get("outcome") not in
                    ("QUEUED", "EXECUTING", "COMPLETED", "FAILED", "REJECTED", "INTERRUPTED", "INDETERMINATE",
                     "DISPATCHED")):
                raise ValueError("Command receipt mismatch; result unknown")
            receipt = _receipt(command, result["outcome"], error=str(result.get("error", ""))[:300])
            if result["outcome"] == "REJECTED" and result.get("dispatch_attempted") is False:
                receipt["dispatch_attempted"] = False
        except Exception as error:
            receipt = _receipt(command, "INDETERMINATE", error=type(error).__name__ + ": " + str(error)[:200])
        db.execute("UPDATE commands SET receipt=? WHERE id=?", (json.dumps(receipt), command["command_id"]))
        response = jsonify(schema_version=1, receipt=receipt, duplicate=False)
        if vi_mode:
            finished = time.perf_counter()
            timings = (("approval", authorized - started), ("reserve", reserved - authorized),
                       ("vi", finished - reserved), ("command", finished - started))
            response.headers["Server-Timing"] = ", ".join(
                f"{name};dur={seconds * 1000:.2f}" for name, seconds in timings)
        return response
    finally:
        db.close()


def control_telemetry():
    """Compatibility helper: one standard attribute, no second projection."""
    from acq_telemetry_api import present_snapshot
    proxy = tango_gateway.create_device_proxy(DEVICE)
    proxy.set_timeout_millis(1500)
    state, value = proxy.read_attributes(["State", "telemetry_json"])
    if state.has_failed or value.has_failed:
        raise ValueError("Standard telemetry unavailable")
    return present_snapshot(value.value, str(state.value))
