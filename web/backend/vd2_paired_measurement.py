"""10 Hz Bruit and paired capture with an operator-controlled beam handoff."""

from dataclasses import replace
from itertools import count
from pathlib import Path
from threading import Lock
from uuid import uuid4

from vd2_direct_recording import stop_live_for_paired
from vd2_measurement_protocol import Vd2ProtocolError
from vd2_paired_acquisition import TRIGGER_SOURCES
from vd2_paired_storage import select_dark_artifact
from vd2_project_manifest import MANIFEST_NAME, load_manifest


ACTIVE = frozenset({"bruit", "awaiting_faraday", "paired"})


def _reserve_sample_folder(root, requested):
    try:
        samples = load_manifest(root / MANIFEST_NAME)["samples"]
    except FileNotFoundError:
        samples = {}
    existing = {name.casefold() for name in samples}
    for index in count():
        suffix = f"_{index}" if index else ""
        name = requested[:120 - len(suffix)].rstrip(". ") + suffix
        if name.casefold() in existing:
            continue
        folder = root / name
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder


class PairedMeasurement:
    def __init__(self):
        self._lock = Lock()
        self._state = {"status": "idle"}
        self._plan = None

    def status(self, dark, paired):
        with self._lock:
            state = self._state
            if state["status"] == "bruit" and dark.get("job_id") == state["job_id"]:
                if dark["status"] == "completed":
                    artifact = dark.get("artifact_id")
                    if artifact and dark.get("capture_rate") == 10:
                        state.update(status="awaiting_faraday", bruit_artifact_id=artifact)
                    else:
                        state.update(status="failed", error="A verified 10 Hz Bruit artifact is required")
                elif dark["status"] == "failed":
                    state.update(status="failed", error=dark.get("error") or "Bruit recording failed")
            if (state["status"] == "paired" and paired.get("job_id") == state["paired_job_id"]
                    and not paired["active"]):
                final = paired["status"] if paired["status"] in {"completed", "stopped"} else "failed"
                state.update(status=final, close_faraday=True, h5_path=paired.get("h5_path"), error=paired.get("error"))
            return state.copy()

    def start(self, api, plan, frames, measure_bruit=True):
        state = self.status(api._measurement_protocol.status(), api._paired_acquisition.status())
        if state["status"] in ACTIVE or state.get("close_faraday"):
            raise Vd2ProtocolError("Finish the current 10 Hz measurement before starting another")
        if type(measure_bruit) is not bool:
            raise Vd2ProtocolError("Choose whether to measure Bruit")
        minimum = 8 if plan.mode == "precision" else 2
        if measure_bruit and (type(frames) is not int or not minimum <= frames <= 65535):
            raise Vd2ProtocolError(f"10 Hz Bruit requires {minimum}–65535 frames")
        root = Path(plan.output_root)
        if not measure_bruit:
            select_dark_artifact(root, plan.sample_name, "latest")
        folder = _reserve_sample_folder(root, plan.sample_name)
        plan = replace(plan, sample_name=folder.name, guided=True)
        try:
            if measure_bruit:
                dark = api._measurement_protocol._build_request(
                    "BRUIT", frames, plan.output_root, plan.sample_name, plan.sample_description, "none"
                )
                dark = replace(dark, paired_dark_trigger=TRIGGER_SOURCES[plan.trigger_source],
                               reference_calibration_key=plan.reference_calibration_key)
                review = api._phase_destinations.review(dark)
                if review["conflict"]:
                    raise Vd2ProtocolError("The new sample folder was claimed; start the measurement again")
                dark = api._phase_destinations.consume(review["choices"]["record"]["token"], dark)
                job_id = api._measurement_protocol.start_request(dark)["job_id"]
            else:
                try:
                    coordinator = api.DeviceProxy(api.VD2_COORDINATOR_DEVICE)
                    coordinator.set_timeout_millis(30_000)
                    stop_live_for_paired(coordinator)
                except Exception as exc:
                    raise Vd2ProtocolError(f"Could not prepare the 10 Hz camera: {exc}") from exc
                job_id = uuid4().hex
        except Exception:
            try:
                folder.rmdir()
            except OSError:
                pass
            raise
        with self._lock:
            self._plan = plan
            self._state = {"job_id": job_id, "status": "bruit" if measure_bruit else "awaiting_faraday",
                           "sample_name": plan.sample_name, "bruit_frames": frames if measure_bruit else 0,
                           "close_faraday": False, "error": ""}
            return self._state.copy()

    def confirm(self, api, job_id):
        state = self.status(api._measurement_protocol.status(), api._paired_acquisition.status())
        with self._lock:
            if state.get("job_id") != job_id or state["status"] != "awaiting_faraday":
                raise Vd2ProtocolError("This measurement is not waiting for Faraday confirmation")
            plan = replace(self._plan, reuse_bruit=state.get("bruit_artifact_id", "latest"))
            try:
                paired = api._paired_acquisition.start(api, plan)
            except Exception:
                self._state.update(status="failed", close_faraday=True, error="Paired acquisition did not start")
                raise
            self._state.update(status="paired", paired_job_id=paired["job_id"])
            return self._state.copy(), paired

    def acknowledge(self, job_id, action):
        with self._lock:
            state = self._state
            if state.get("job_id") != job_id:
                raise Vd2ProtocolError("This measurement has changed")
            if action == "cancel" and state["status"] == "awaiting_faraday":
                state.update(status="cancelled", close_faraday=True)
            elif action in {"closed", "left_open"} and state.get("close_faraday"):
                state.update(close_faraday=False, faraday_disposition=action)
            else:
                raise Vd2ProtocolError("That Faraday action is not available")
            return state.copy()
