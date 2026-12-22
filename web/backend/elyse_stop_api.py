"""Password-protected Prepare experiment workflow, owned by the local Web process."""
from collections import deque
import os
from pathlib import Path
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import get_jwt, get_jwt_identity
from werkzeug.security import check_password_hash

import acq_control_api as acq
from elyse_stop import Hardware, Sequence, STEPS, OPERATIONS
from experiment_lifecycle import ExperimentLifecycle
from experiment_readiness import EXPERIMENT_MUTATION_LOCK
from hardware_authorization import Operation, AuthorizationError, authorize_runtime_operation
from mutation_auth import install_mutation_auth
from vd2_alignment_presets import DEVICE

api = Blueprint("elyse_stop", __name__, url_prefix="/api/elyse/stop")
install_mutation_auth(api, protected_get_endpoints=("status",))
_init = Lock()


class StopJob:
    def __init__(self, path):
        self.lock = Lock()
        self.log = ExperimentLifecycle(path, "ELYSE")
        self.state = self.log.get("job") or {"status": "idle", "job_id": "", "step": -1}
        if self.state["status"] == "interrupted":
            self.state.update(error="Web restarted. Check the console. No command was replayed.", prompt="")
        self.failures = deque()
        self.cancelled = Event()
        self.confirmed = Event()
        self.owner = None

    def snapshot(self):
        with self.lock:
            return dict(self.state, steps=STEPS)

    def save(self, **changes):
        self.state.update(changes)
        self.log.record(self.state, dict(kind=self.state["status"], step=self.state["step"],
                                         operator=self.state["operator"], detail=self.state.get("detail", ""),
                                         error=self.state.get("error", "")))

    def start(self, previous, operator, session):
        with self.lock:
            if previous != self.state["job_id"] or self.state["status"] == "running":
                raise ValueError("Shutdown state changed. Review the current sequence.")
            if not EXPERIMENT_MUTATION_LOCK.acquire(blocking=False):
                raise ValueError("Wait for the current experiment operation to finish.")
            try:
                self.cancelled.clear()
                self.confirmed.clear()
                self.owner = session
                self.state = dict(job_id=uuid4().hex, operation="shutdown", operator=operator,
                                  step=0, prompt="", detail="Checking both experiments and SuperVision.")
                self.save(status="running")
                Thread(target=self.work, args=(current_app._get_current_object(),),
                       name="elyse-stop", daemon=True).start()
            except Exception:
                self.state.update(status="failed", error="Cannot start the shutdown worker.")
                EXPERIMENT_MUTATION_LOCK.release()
                raise

    def respond(self, job_id, action, session):
        with self.lock:
            if self.state["status"] != "running" or job_id != self.state["job_id"]:
                raise ValueError("This sequence is no longer active.")
            if action == "cancel":
                self.cancelled.set()
            elif (session == self.owner and action in ("pulses", "cooling")
                  and action == self.state["prompt"] and not self.cancelled.is_set()):
                self.save(prompt="", detail=f"Operator confirmed · {action}")
                self.confirmed.set()
            else:
                raise ValueError("Confirmation requires the initiating session and the current step.")

    def check(self):
        if self.cancelled.is_set():
            raise RuntimeError("Cancelled. Check the last command and equipment at the console.")

    def report(self, step, detail):
        with self.lock:
            if self.state["step"] != step:
                self.save(step=step, detail=detail)
            else:
                self.state.update(detail=detail)

    def confirm(self, prompt, message, read):
        with self.lock:
            self.confirmed.clear()
            self.save(prompt=prompt, detail=message)
        end = time.monotonic() + 180
        while not self.confirmed.wait(0.5):
            read()
            if time.monotonic() >= end:
                raise RuntimeError("Confirmation expired. Inspect the console.")
        self.check()

    def work(self, app):
        try:
            with app.app_context():
                detail = Sequence(Hardware(), self.report, self.check, self.confirm).run()
                self.check()
            with self.lock:
                self.save(status="completed", step=len(STEPS), prompt="", detail=detail)
        except Exception as exc:
            with self.lock:
                self.save(status="cancelled" if self.cancelled.is_set() else "failed", prompt="",
                          error=str(exc)[:360], detail="No further commands will be sent.")
        finally:
            EXPERIMENT_MUTATION_LOCK.release()

    def password_ok(self, password):
        directory = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Pyconlyse"
        path = Path(current_app.config.get("ELYSE_STOP_HASH_FILE", directory / "elyse-stop.hash"))
        with self.lock:
            now = time.monotonic()
            while self.failures and now - self.failures[0] >= 60:
                self.failures.popleft()
            if len(self.failures) >= 5:
                return False
            try:
                digest = path.read_text(encoding="ascii").strip()
                if not digest.startswith(("scrypt:", "pbkdf2:")):
                    raise ValueError()
                valid = isinstance(password, str) and 0 < len(password) <= 128 and check_password_hash(digest, password)
            except (OSError, ValueError):
                raise ValueError("Shutdown password is not configured on this server.") from None
            if not valid:
                self.failures.append(now)
            return valid


def job():
    with _init:
        if "elyse_stop" not in current_app.extensions:
            current_app.extensions["elyse_stop"] = StopJob(Path(current_app.instance_path) / "elyse_stop.sqlite3")
        return current_app.extensions["elyse_stop"]


@api.before_request
def operator_access():
    try:
        if not acq._uses_supervision_vi():
            return jsonify(error="SuperVision VI is required for STOP ELYSE."), 503
        context = acq._supervision_context(read_only=request.method == "GET")
        session = acq._supervision_session(context)
        if not session:
            return jsonify(error="A signed-in SuperVision operator is required."), 403
        if request.method == "POST" and (request.mimetype != "application/json"
                or not request.content_length or request.content_length > 1024):
            return jsonify(error="A bounded JSON request is required."), 400
    except (acq.AccessError, acq.LocalConsoleError):
        return jsonify(error="Use the approved SuperVision console."), 403


@api.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@api.get("")
def status():
    return jsonify(job().snapshot())


@api.post("")
def control():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("job_id"), str):
        return jsonify(error="Invalid shutdown request."), 400
    action = body.get("action")
    state = job()
    try:
        if action == "start":
            if set(body) != {"action", "password", "job_id", "confirmed"} or body["confirmed"] is not True:
                return jsonify(error="Confirm the ELYSE shutdown sequence."), 400
            if not state.password_ok(body["password"]):
                return jsonify(error="Invalid shutdown password or too many attempts. Retry after one minute."), 403
            intent = Operation(method="POST", route_id="elyse.stop", action="execute", targets=(
                {"device": acq.SUPERVISION_VI_HOST, "command": "SignalValueChange"},
                {"device": DEVICE, "command": "set_current"}),
                args={"operations": list(OPERATIONS), "wait_seconds": 300, "target_kv": 8, "step_kv": 0.1,
                      "correction_kv": 7.9, "magnet_step_a": 1, "focale_step_a": 10})
            authorize_runtime_operation(intent, request.headers.get("X-PYCONLYSE-HARDWARE-APPROVAL"))
            state.start(body["job_id"], get_jwt_identity(), get_jwt()["jti"])
        elif action in ("cancel", "pulses", "cooling") and set(body) == {"action", "job_id"}:
            state.respond(body["job_id"], action, get_jwt()["jti"])
        else:
            return jsonify(error="Invalid shutdown action."), 400
    except ValueError as exc:
        return jsonify(error=str(exc)), 409
    except AuthorizationError as exc:
        return jsonify(error=exc.message), exc.status_code
    return jsonify(state.snapshot()), 202

