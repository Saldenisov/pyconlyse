"""V0 iTest return points and a bounded search on measured transient absorption."""

import json
import math
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from statistics import mean, stdev
from threading import Event, Lock, Thread
from uuid import uuid4
from zoneinfo import ZoneInfo

import numpy as np
import tango_gateway
from flask import current_app, jsonify, request

from acq_telemetry_api import present_snapshot, read_live_snapshot
from audit_log import capture_background_activity
from pump_probe_v0_alignment_vi import OPERATIONS, SupervisionAxisSearch, require_operator
from pump_probe_v0_faraday import FARADAY_DAQ as DAQ, read_closed, set_closed
from supervision_vi_command_client import HOST as SUPERVISION_HOST

DEVICE = "ELYSE/pdu/iTest"
REFERENCE_MM = -30.0
REFERENCE_TOLERANCE_MM = 0.1
MAX_ALIGNMENT_TRAVEL_MM = 3.0
BAND_NM = (650.0, 690.0)
PROBES_A = (0.05, 0.025)
MAX_OFFSET_A = 0.10
CYCLES = 5
AVERAGE_SECONDS = 1.0
EXTENDED_AVERAGE_SECONDS = 2.0
MIN_GAIN_MOD = 0.1
VI_MAP = Path(__file__).resolve().parents[1] / "frontend" / "src" / "elyseSupervisionWorkspace.json"
VI_LABELS = {"Phase HF / Laser": "Phase HF / Laser", "Focale": "Focus",
             "Correcteur H2": "HD (H2)", "Correcteur V2": "VD (V2)"}


def _day():
    return datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()


def _reference_position(api):
    if not api.STAGE_MIN_MM <= REFERENCE_MM <= api.STAGE_MAX_MM:
        raise ValueError("The physical alignment position is outside the configured delay line range")
    return REFERENCE_MM


class Presets:
    def __init__(self, path):
        self.path = Path(path)

    def _open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("""CREATE TABLE IF NOT EXISTS v0_alignment_presets (
            seq INTEGER PRIMARY KEY, local_day TEXT NOT NULL, payload TEXT NOT NULL)""")
        return db

    def save(self, channels, *, supervision, search=None, day=None, reference_mm=None):
        snapshot = {
            "id": uuid4().hex,
            "day": day or _day(),
            "saved_at": datetime.now(ZoneInfo("Europe/Paris")).isoformat(),
            "reference_mm": reference_mm,
            "currents": [{"id": c["id"], "name": c["name"], "value": c["value"]} for c in channels],
            "supervision": supervision,
            "search": search,
        }
        with closing(self._open()) as db, db:
            db.execute("INSERT INTO v0_alignment_presets(local_day, payload) VALUES (?, ?)",
                       (snapshot["day"], json.dumps(snapshot, allow_nan=False)))
        return snapshot

    def latest(self, *, previous=False, day=None):
        with closing(self._open()) as db:
            row = db.execute(
                "SELECT payload FROM v0_alignment_presets WHERE local_day < ? ORDER BY local_day DESC, seq DESC LIMIT 1"
                if previous else
                "SELECT payload FROM v0_alignment_presets WHERE local_day <= ? ORDER BY local_day DESC, seq DESC LIMIT 1",
                (day or _day(),),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def history(self):
        with closing(self._open()) as db:
            rows = db.execute(
                """SELECT json_extract(payload, '$.id'), local_day, json_extract(payload, '$.saved_at')
                   FROM v0_alignment_presets ORDER BY local_day DESC, seq DESC"""
            ).fetchall()
        return [{"id": preset_id, "day": day, "saved_at": saved_at} for preset_id, day, saved_at in rows]

    def get(self, preset_id):
        if (not isinstance(preset_id, str) or len(preset_id) != 32
                or any(char not in "0123456789abcdef" for char in preset_id)):
            return None
        with closing(self._open()) as db:
            row = db.execute(
                "SELECT payload FROM v0_alignment_presets WHERE json_extract(payload, '$.id') = ?",
                (preset_id,),
            ).fetchone()
        return json.loads(row[0]) if row else None


def supervision_values(telemetry, rows):
    publications = telemetry["snapshot"]["publications"]
    result = {}
    if telemetry["server_state"] != "ON":
        raise ValueError("SuperVision readback is unavailable")
    for row in rows:
        name = VI_LABELS.get(row["label"])
        if name is None:
            continue
        binding = row["consigne"]
        bank = publications.get(binding["bank"], {})
        data = bank.get("data")
        if (bank.get("stale") is not False or bank.get("error", {}).get("status") is not False
                or bank.get("error", {}).get("code") != 0 or not isinstance(data, list)
                or binding["index"] >= len(data)):
            raise ValueError(f"{name} setpoint is unavailable or stale")
        value = data[binding["index"]]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"{name} setpoint is invalid")
        result[name] = {"value": value, "unit": row["unit"]}
    return result


def read_supervision():
    rows = json.loads(VI_MAP.read_text(encoding="utf-8"))["lines"]["direct"]["rows"]
    return supervision_values(present_snapshot(*read_live_snapshot()), rows)


def _is_dipole_one(name):
    return "".join(c for c in name.lower() if c.isalnum()) in {"dip1", "dipole1"}


def _v0_slots():
    db = tango_gateway.create_database()
    tabs = db.get_device_property(DEVICE, "tab_config").get("tab_config", [])
    config = json.loads("".join(tabs))
    direct = next((tab for key, tab in config.items() if key.upper() in {"V0", "VD"}), {})
    slots = {int(slot) for slot in direct.get("slots", [])}
    if not slots or direct.get("enabled") is False:
        raise ValueError("V0 iTest slots are not configured")
    return slots


def read_channels(itest, configured_slots):
    if str(itest.state()).rsplit(".", 1)[-1] != "ON":
        raise ValueError("iTest must be ON")
    keys = ("ids", "names", "states", "currents_setpoint", "currents_meas", "current_limits")
    attributes = itest.read_attributes(list(keys))
    values = {key: attr.value for key, attr in zip(keys, attributes, strict=True)}
    if any(value is None for value in values.values()):
        raise ValueError("iTest readback is incomplete")
    ids = list(map(int, values["ids"]))
    names = list(map(str, values["names"]))
    dipoles = [slot for slot, name in zip(ids, names, strict=True)
               if _is_dipole_one(name)]
    if len(dipoles) != 1:
        raise ValueError("Cannot uniquely identify Dipole 1 in iTest")
    slots = configured_slots | {dipoles[0]}
    if len(set(ids)) != len(ids) or not slots.issubset(ids):
        raise ValueError("The V0 iTest slot map does not match the controller")
    channels = []
    for slot in sorted(slots):
        index = ids.index(slot)
        low, high = map(float, values["current_limits"][2 * index:2 * index + 2])
        channel = {
            "id": slot, "name": names[index], "on": values["states"][index] == 1,
            "value": float(values["currents_setpoint"][index]),
            "measured": float(values["currents_meas"][index]), "low": low, "high": high,
        }
        if (not all(math.isfinite(channel[key]) for key in ("value", "measured", "low", "high"))
                or low >= high or not low <= channel["value"] <= high):
            raise ValueError(f"{names[index]} current or limits are invalid")
        channels.append(channel)
    return channels


def band_mean(wavelengths, od):
    axis = np.asarray(wavelengths, dtype=float)
    values = np.asarray(od, dtype=float)
    if (axis.ndim != 1 or axis.shape != values.shape or not len(axis)
            or not np.isfinite(axis).all() or axis.min() > BAND_NM[0] or axis.max() < BAND_NM[1]):
        raise ValueError("The calibrated spectrum must cover 650–690 nm")
    band = values[(axis >= BAND_NM[0]) & (axis <= BAND_NM[1])]
    valid = band[np.isfinite(band)]
    if band.size < 5 or valid.size < math.ceil(0.9 * band.size):
        return None
    return float(valid.mean() * 1000)


def _gain(candidate, current):
    uncertainty = 2 * math.hypot(candidate[1], current[1])
    return candidate[0] - current[0] - uncertainty > MIN_GAIN_MOD


def _needs_more_cycles(candidate, reference):
    if reference is None:
        return candidate[1] > MIN_GAIN_MOD or candidate[0] - 3 * candidate[1] <= MIN_GAIN_MOD
    uncertainty = 2 * math.hypot(candidate[1], reference[1])
    return abs(candidate[0] - reference[0] - MIN_GAIN_MOD) <= uncertainty


def _signal_estimate(samples):
    midpoint = len(samples) // 2
    drift = abs(mean(samples[:midpoint]) - mean(samples[midpoint:])) / 2
    return mean(samples), max(stdev(samples) / math.sqrt(len(samples)), drift)


def maximize(position, bounds, measure, move, report):
    """Compare both directions at two scales and re-measure the selected point."""
    origin = list(position)
    baseline = measure()
    if baseline[0] <= max(0.1, 3 * baseline[1]):
        raise ValueError("No significant positive OD at the saved point. Check beam and delay.")
    best = list(origin)
    score = baseline
    trials = 1
    for step in PROBES_A:
        for index, (low, high) in enumerate(bounds):
            here = list(best)
            for direction in (1, -1):
                proposed = round(here[index] + direction * step, 3)
                if not low <= proposed <= high or abs(proposed - origin[index]) > MAX_OFFSET_A + 1e-8:
                    continue
                candidate = list(here)
                candidate[index] = proposed
                move(candidate)
                result = measure(score)
                trials += 1
                if _gain(result, score):
                    best, score = candidate, result
                report(index, proposed, step, trials, result[0], score[0])
            move(best)
    final = measure(baseline)
    if best != origin and not _gain(final, baseline):
        move(origin)
        best, final = origin, measure()
    return best, {"baseline_mod": baseline[0], "final_mod": final[0], "stderr_mod": final[1],
                  "trials": trials, "band_nm": BAND_NM}


class Stopped(RuntimeError):
    pass


class AlignmentHardware:
    def __init__(self, api, stop, reference_mm=None):
        self.api = api
        self.stop = stop
        self.itest = api._tango_proxy(DEVICE, timeout_ms=3000)
        self.slots = _v0_slots()
        self.daq = None
        self.channels = self.read()
        self.known = [item["value"] for item in self.channels]
        self.axis = None
        self.live_device = None
        self.changed = False
        self.reference_mm = reference_mm

    def read(self):
        return read_channels(self.itest, self.slots)

    def checkpoint(self):
        if self.stop.is_set():
            raise Stopped("Stopped at the last confirmed current settings.")

    def match(self, snapshot):
        if [(c["id"], c["name"]) for c in snapshot["currents"]] != [
                (c["id"], c["name"]) for c in self.channels]:
            raise ValueError("The saved iTest map no longer matches V0")
        values = [c["value"] for c in snapshot["currents"]]
        self.validate(self.channels, values)
        return values

    @staticmethod
    def validate(channels, values):
        if not all(math.isfinite(v) and c["low"] <= v <= c["high"] for c, v in zip(channels, values, strict=True)):
            raise ValueError("A saved or proposed current exceeds its iTest limits")

    def verify(self, transition=None):
        self.checkpoint()
        actual = self.read()
        if ([(c["id"], c["name"], c["on"]) for c in actual]
                != [(c["id"], c["name"], c["on"]) for c in self.channels]):
            raise RuntimeError("iTest channel mapping or output state changed outside this operation")
        for index, (channel, expected) in enumerate(zip(actual, self.known, strict=True)):
            if abs(channel["value"] - expected) <= 0.0005:
                continue
            if transition is not None and index == transition[0] and abs(channel["value"] - transition[1]) <= 0.0005:
                continue
            raise RuntimeError("iTest settings changed outside this operation")
        self.validate(actual, self.known)
        return actual

    def settle(self, transition=None):
        deadline = time.monotonic() + 8
        while True:
            actual = self.verify(transition)
            if all(abs(c["value"] - value) <= 0.0005 and
                   (not c["on"] or abs(c["measured"] - value) <= 0.01)
                   for c, value in zip(actual, self.known, strict=True)):
                return actual
            if time.monotonic() >= deadline:
                raise RuntimeError("iTest current readback did not settle")
            self.stop.wait(0.2)

    def move(self, values):
        self.validate(self.channels, values)
        if any(not c["on"] and abs(value - current) > 0.0005
               for c, value, current in zip(self.channels, values, self.known, strict=True)):
            raise ValueError("A target iTest output is OFF. Enable it before changing its current.")
        for index, value in enumerate(values):
            if abs(value - self.known[index]) <= 0.0005:
                continue
            actual = self.verify()
            self.validate(actual, values)
            previous = self.known[index]
            self.changed = True
            self.itest.command_inout("set_current", [float(actual[index]["id"]), float(value)])
            self.known[index] = value
            self.settle((index, previous))

    def faraday_closed(self):
        return read_closed(self.daq)

    def set_faraday(self, closed):
        set_closed(self.daq, closed)
        with self.api._emulator._lock:
            self.api._emulator._faraday_closed = closed

    def live_cycle(self):
        controller = self.api._emulator
        self.checkpoint()
        with controller._lock:
            if (controller._control_mode_locked() != "tango" or not controller._real_time
                    or controller._running or controller._tango_stop_event is not None
                    or not controller._tango_done_event.is_set()):
                raise ValueError("Start V0 Real time in Alignment and leave Acquisition stopped")
            device = controller._hardware_config["andor_device"]
            if self.live_device is not None and self.live_device != device:
                raise RuntimeError("The Andor source changed during search")
            self.live_device = device
            controller._sync_locked()
            if (controller._andor_error or not controller._quality_cycles
                    or not controller._last_spectra.get("background_available")):
                return None
            cycle = controller._quality_cycles[-1]
            if cycle["frame"] != controller._spectrometer_frames:
                return None
            return cycle["id"], tuple(controller._wavelengths), list(controller._live_od)

    def require_reference_position(self):
        controller = self.api._emulator
        with controller._lock:
            target = controller._tango_motion_target_locked()
        delay, _sample, motion, _error = controller._read_tango_motion(target)
        state = (motion or {}).get("delay_line_state", "").rsplit(".", 1)[-1]
        if (state not in {"ON", "STANDBY"} or delay is None or not math.isfinite(delay)
                or abs(delay - self.reference_mm) > REFERENCE_TOLERANCE_MM):
            raise ValueError(f"Delay line has not settled at {self.reference_mm:g} mm")

    def position_for_search(self):
        controller = self.api._emulator
        self.checkpoint()
        with controller._lock:
            if controller._control_mode_locked() != "tango" or controller._running:
                raise ValueError("V0 must be in Tango mode with Acquisition stopped")
            target = controller._tango_motion_target_locked()
        delay, _sample, motion, detail = controller._read_tango_motion(target)
        state = (motion or {}).get("delay_line_state", "").rsplit(".", 1)[-1]
        if delay is None or not math.isfinite(delay) or state not in {"ON", "STANDBY"}:
            raise ValueError(f"Delay line is unavailable or moving: {detail or state}")
        travel = abs(delay - self.reference_mm)
        if travel > MAX_ALIGNMENT_TRAVEL_MM:
            raise ValueError(f"Alignment target {self.reference_mm:g} mm is {travel:.2f} mm from readback "
                             f"{delay:g} mm; maximum alignment travel is {MAX_ALIGNMENT_TRAVEL_MM:g} mm")
        if travel <= REFERENCE_TOLERANCE_MM:
            return
        try:
            with controller._lock:
                if target != controller._tango_motion_target_locked():
                    raise ValueError("Delay line routing changed during search")
                controller._move_owis_axis_locked(target[1], self.reference_mm)
                controller._set_position_mm = self.reference_mm
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                self.checkpoint()
                try:
                    self.require_reference_position()
                    return
                except ValueError:
                    self.stop.wait(0.2)
            raise RuntimeError(f"Delay line did not reach {self.reference_mm:g} mm within 30 s")
        except Exception:
            with controller._lock:
                if target == controller._tango_motion_target_locked():
                    controller._stop_owis_axis_locked(target[1])
                    position, _, _, _ = controller._read_tango_motion(target)
                    if position is not None and math.isfinite(position):
                        controller._set_position_mm = position
            raise

    def measure(self, reference=None, *, verify_faraday=True):
        if verify_faraday:
            self.require_reference_position()
            if self.faraday_closed():
                raise RuntimeError("Faraday closed during the search")
        first = self.live_cycle()
        seen = {first[0]} if first else set()
        samples = []
        started = time.monotonic()
        deadline = started + 7
        seconds = AVERAGE_SECONDS
        min_cycles = CYCLES
        while True:
            packet = self.live_cycle()
            if packet and packet[0] not in seen:
                token, axis, od = packet
                seen.add(token)
                if self.axis is not None and self.axis != axis:
                    raise ValueError("The wavelength calibration changed during search")
                self.axis = axis
                score = band_mean(axis, od)
                if score is not None:
                    samples.append(score)
            now = time.monotonic()
            duration = now - started
            if len(samples) >= min_cycles and duration >= seconds:
                estimate = _signal_estimate(samples)
                if (verify_faraday and min_cycles == CYCLES
                        and _needs_more_cycles(estimate, reference)):
                    seconds = EXTENDED_AVERAGE_SECONDS
                    min_cycles = 2 * CYCLES
                else:
                    self.last_measurement = {"cycles": len(samples), "averaging_s": round(duration, 3),
                                             "stderr_mod": estimate[1]}
                    return estimate
            if now >= deadline:
                raise RuntimeError("Not enough fresh, valid Andor cycles in 650–690 nm")
            self.stop.wait(0.12)


def bind(api):
    state_lock = Lock()
    stop = Event()
    job = {"status": "idle"}

    def repository():
        return Presets(os.environ.get("PYCONLYSE_V0_EXPERIMENT_STATE_DB") or
                       Path.home() / ".pyconlyse" / "experiment_preparation_v0.sqlite3")

    def update(**values):
        with state_lock:
            job.update(values)

    def work(operation, snapshot, app, audit, include_vi, reference_mm):
        result = {"status": "completed", "phase": "Settings restored"}
        hardware = None
        opened_here = False
        history = []
        best_channels = None
        vi_at_start = None
        started_live = False
        vi = None
        try:
            hardware = AlignmentHardware(api, stop, reference_mm)
            targets = hardware.match(snapshot)
            hardware.settle()
            if include_vi:
                with app.app_context():
                    vi = SupervisionAxisSearch(read_supervision, hardware.checkpoint)
            if operation == "search":
                if any(abs(value - original) > MAX_OFFSET_A + 1e-8
                       for value, original in zip(targets, hardware.known, strict=True)):
                    raise ValueError("The saved iTest settings are outside the search radius from the current settings")
                if vi is not None and any(
                        abs(snapshot["supervision"][name]["value"] - value) > 1e-6
                        for name, value in vi.values.items()):
                    raise ValueError("Save the current SuperVision settings before starting the bounded search")
                if not any(channel["on"] and _is_dipole_one(channel["name"]) for channel in hardware.channels):
                    raise ValueError("Dipole 1 output must already be ON")
                hardware.daq = api._tango_proxy(DAQ, timeout_ms=2500)
                originally_closed = hardware.faraday_closed()
                update(phase=f"Moving delay line to {reference_mm:g} mm")
                hardware.position_for_search()
                hardware.checkpoint()
                if not api._emulator._real_time:
                    update(phase="Starting Andor Real time")
                    started_live = True
                    api._emulator.set_real_time(True)
                update(phase="Checking fresh Andor spectra")
                hardware.measure(verify_faraday=False)
            if vi is not None:
                with app.app_context():
                    vi.restore(snapshot["supervision"], lambda phase: update(phase=phase))
            update(phase="Restoring the saved iTest currents")
            hardware.move(targets)
            if operation == "search":
                with app.app_context():
                    vi_at_start = read_supervision()

                def chart_point():
                    supervision = vi.values if vi is not None else {
                        name: state["value"] for name, state in vi_at_start.items()
                    }
                    return {**{c["name"]: value for c, value in zip(hardware.channels, hardware.known, strict=True)},
                            **supervision}

                update(origin=chart_point())
                hardware.checkpoint()
                update(phase="Checking Faraday and measuring the reference")
                if hardware.faraday_closed() != originally_closed:
                    raise RuntimeError("Faraday position changed while preparing Alignment")
                opened_here = originally_closed
                hardware.set_faraday(False)
                bounds = [(max(c["low"], start["value"] - MAX_OFFSET_A),
                           min(c["high"], start["value"] + MAX_OFFSET_A)) if c["on"] else (c["value"], c["value"])
                          for c, start in zip(hardware.verify(), hardware.channels, strict=True)]

                def report(index, current, step, trials, score, best):
                    name = hardware.channels[index]["name"]
                    history.append({"channel": name, "current_a": current, "step_a": step,
                                    "score_mod": score, "best_mod": best,
                                    "point": chart_point(), **hardware.last_measurement})
                    update(phase=f"Testing {name}", trials=trials, score_mod=score, best_mod=best,
                           comparisons=list(history))

                _, stats = maximize(
                    targets, bounds, hardware.measure, hardware.move, report,
                )
                if vi is not None:
                    def report_vi(name, value, step, score, best):
                        unit = "°" if name == "Phase HF / Laser" else "A"
                        history.append({"channel": name, "value": value, "step": step, "unit": unit,
                                        "score_mod": score, "best_mod": best,
                                        "point": chart_point(), **hardware.last_measurement})
                        update(phase=f"Testing {name}", trials=len(history) + 1, score_mod=score,
                               best_mod=best, comparisons=list(history))

                    with app.app_context():
                        vi_best = vi.optimize(hardware.measure(), hardware.measure, _gain, report_vi)
                        final, stderr = hardware.measure(vi_best)
                        vi_at_start = read_supervision()
                    stats.update(final_mod=final, stderr_mod=stderr, trials=len(history) + 1)
                stats["comparisons"] = history
                stats["reference_mm"] = reference_mm
                best_channels = hardware.settle()
                result.update(phase="Search finished", result=stats)
        except Stopped as exc:
            result = {"status": "stopped", "phase": str(exc)}
        except Exception as exc:
            result = {"status": "failed", "error": str(exc)}
            if hardware and hardware.changed:
                result["error"] += ". Verify the current iTest readback before retrying."
        finally:
            if opened_here:
                try:
                    hardware.set_faraday(True)
                    result["faraday"] = "closed"
                except Exception as exc:
                    result.update(status="failed", error=f"{result.get('error', '')} Faraday closure unverified: {exc}".strip())
            try:
                if best_channels is not None and result["status"] == "completed":
                    with app.app_context():
                        vi_at_end = read_supervision()
                        if vi_at_end != vi_at_start:
                            raise ValueError("The SuperVision setpoints changed during search")
                        result["saved"] = repository().save(
                            best_channels, supervision=vi_at_end, search=result["result"], reference_mm=reference_mm)
            except Exception as exc:
                result.update(status="failed", error=f"Search result found, but the settings could not be saved: {exc}")
            finally:
                if started_live and result["status"] != "completed":
                    try:
                        api._emulator.set_real_time(False)
                    except Exception as exc:
                        result.update(status="failed", error=f"{result.get('error', '')} Real time stop unverified: {exc}".strip())
                update(**result)
                api.EXPERIMENT_MUTATION_LOCK.release()
                if audit is not None:
                    audit(f"v0.alignment.{operation}", result)

    @api.pump_probe_v0_api.get("/alignment/settings")
    def v0_alignment_settings():
        with state_lock:
            status = dict(job)
        try:
            presets = repository()
            return jsonify(success=True, job=status, latest=presets.latest(), reference_mm=_reference_position(api),
                           previous=presets.latest(previous=True),
                           averaging={"seconds": AVERAGE_SECONDS, "extended_seconds": EXTENDED_AVERAGE_SECONDS,
                                      "cycles": CYCLES, "extended_cycles": 2 * CYCLES})
        except (OSError, sqlite3.Error, ValueError) as exc:
            return jsonify(success=False, error=str(exc)), 503

    @api.pump_probe_v0_api.get("/alignment/settings/history")
    def v0_alignment_settings_history():
        try:
            return jsonify(success=True, presets=repository().history())
        except (OSError, sqlite3.Error) as exc:
            return jsonify(success=False, error=str(exc)), 503

    @api.pump_probe_v0_api.post("/alignment/settings")
    def v0_alignment_command():
        payload = request.get_json(silent=True)
        if (not isinstance(payload, dict) or set(payload) - {"action", "preset_id", "include_vi"}
                or type(payload.get("include_vi", False)) is not bool):
            return jsonify(success=False, error="Invalid Alignment request"), 400
        action = payload.get("action")
        if action == "stop":
            with state_lock:
                if job["status"] == "running":
                    stop.set()
                    job.update(phase="Stopping")
            return jsonify(success=True)
        if action not in ("save", "restore", "search"):
            return jsonify(success=False, error="Unknown Alignment action"), 400
        if not api.EXPERIMENT_MUTATION_LOCK.acquire(blocking=False):
            return jsonify(success=False, error="Another experiment operation is active"), 409
        started = False
        try:
            controller = api._emulator
            with controller._lock:
                if (controller._running or controller._tango_stop_event is not None
                        or not controller._tango_done_event.is_set()):
                    raise ValueError("Wait for V0 Acquisition to stop and finish cleanup")
            presets = repository()
            if action == "save":
                hardware = AlignmentHardware(api, Event())
                snapshot = presets.save(hardware.settle(), supervision=read_supervision(), reference_mm=_reference_position(api))
                return jsonify(success=True, saved=snapshot)
            preset_id = payload.get("preset_id")
            snapshot = presets.get(preset_id) if action == "restore" else presets.latest()
            if not snapshot or preset_id != snapshot["id"]:
                raise ValueError("The requested return point changed or is unavailable; refresh first")
            args = {"preset": snapshot["id"], "currents": snapshot["currents"]}
            targets = [{"device": DEVICE, "command": "set_current"}]
            include_vi = payload.get("include_vi", False)
            if include_vi:
                require_operator()
                if not snapshot.get("supervision"):
                    raise ValueError("Save a new point with SuperVision settings first")
                args.update(supervision=snapshot["supervision"], vi_operations=list(OPERATIONS))
                targets.append({"device": SUPERVISION_HOST, "command": "SignalValueChange"})
            reference_mm = None
            if action == "search":
                reference_mm = _reference_position(api)
                args.update(band_nm=BAND_NM, reference_mm=reference_mm, probes_a=PROBES_A,
                            max_stage_travel_mm=MAX_ALIGNMENT_TRAVEL_MM,
                            averaging_s=[AVERAGE_SECONDS, EXTENDED_AVERAGE_SECONDS],
                            averaging_cycles=[CYCLES, 2 * CYCLES],
                            max_offset_a=MAX_OFFSET_A, search_channels=[c["name"] for c in snapshot["currents"]],
                            faraday="open for search; restore original position")
                config = controller.hardware_config()
                targets.extend([{"device": DAQ, "command": "write_digital_output"},
                                {"device": config["owis_aggregator_device"], "command": "move_axis"},
                                {"device": config["owis_aggregator_device"], "command": "stop_axis"},
                                *api._v0_targets(config, "v0.realtime")])
            route = f"v0.alignment.{action}"
            blocked = api.require_http_hardware(route, targets, args, route_id=route,
                                                wrapper_fields={"action", "preset_id", "include_vi"})
            if blocked is not None:
                return blocked
            with state_lock:
                stop.clear()
                job.clear()
                job.update(status="running", operation=action, phase="Checking equipment", preset_day=snapshot["day"])
            worker = Thread(target=work, args=(action, snapshot, current_app._get_current_object(),
                                                capture_background_activity(), include_vi, reference_mm),
                            name="v0-alignment", daemon=True)
            worker.start()
            started = True
            return jsonify(success=True), 202
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 409
        except PermissionError as exc:
            return jsonify(success=False, error=str(exc)), 403
        except Exception as exc:
            if not started:
                update(status="failed", error=str(exc))
            return jsonify(success=False, error=str(exc)), 503
        finally:
            if not started:
                api.EXPERIMENT_MUTATION_LOCK.release()
