"""V0 water-onset calibration from ordinary, completed Tango RAW scans."""

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

import h5py
import numpy as np
from flask import jsonify, request
from scipy.special import ndtr

from pump_probe_v0_config import MM_PER_PS, STAGE_MIN_MM, STAGE_MAX_MM
from pump_probe_v0_scanplan import build_scan_plan


SCHEMA = "pyconlyse-v0-real-zero-v1"
STAGES = ("coarse", "refine", "fine")
WATER_BAND_NM = (640.0, 660.0)
COARSE_WINDOW_PS = (-300, 300)
GAUSSIAN_FWHM_PS = 10.0
FINE_WINDOW_PS = (-30.0, 30.0)
_manifest_lock = Lock()


def _now():
    return datetime.now(timezone.utc).isoformat()


def stage_plan(stage, *, center_ps=0.0):
    """Make validated stage targets in the existing signed V0 convention."""
    if stage not in STAGES:
        raise ValueError("Invalid Real Zero stage")
    if type(center_ps) not in (int, float) or not np.isfinite(center_ps):
        raise ValueError("The estimated Real Zero must be a finite number")
    if stage == "coarse":
        lower, upper = COARSE_WINDOW_PS
        step, shots = 50, 1
    else:
        lower, upper = map(int, FINE_WINDOW_PS)
        step, shots = (2, 1) if stage == "refine" else (1, 3)
    delays = list(range(lower, upper + 1, step))
    settings = {
        "delay_points_ps": delays,
        "point_count": len(delays),
        "scan_start_ps": delays[0],
        "delay_step_ps": delays[1] - delays[0],
        "scan_span_ps": delays[-1] - delays[0],
        "pulses_per_point": shots,
        "real_zero_ps": float(center_ps),
    }
    plan = build_scan_plan(settings, MM_PER_PS, STAGE_MIN_MM, STAGE_MAX_MM)
    return {"stage": stage, "settings": settings, "plan": plan.to_dict()}


def water_kinetics(wavelengths, od, band_nm=WATER_BAND_NM):
    """Extract the median finite OD across the water-onset spectral band."""
    wavelengths = np.asarray(wavelengths, dtype=float)
    od = np.asarray(od, dtype=float)
    if wavelengths.ndim != 1 or od.ndim != 2 or od.shape[0] != wavelengths.size:
        raise ValueError("Water scan wavelength and OD axes do not match")
    lo, hi = band_nm
    band = np.isfinite(wavelengths) & (wavelengths >= lo) & (wavelengths <= hi)
    if np.count_nonzero(band) < 3:
        raise ValueError(f"The calibrated spectra must cover the water band at {lo:g}–{hi:g} nm")
    rows = od[band]
    minimum = max(3, (rows.shape[0] + 1) // 2)
    finite = np.isfinite(rows)
    if np.any(np.count_nonzero(finite, axis=0) < minimum):
        raise ValueError("Some delays lack enough finite OD values in the water band")
    return np.nanmedian(np.where(finite, rows, np.nan), axis=0)


def fit_water_onset(delays_ps, signal, *, coarse=False):
    """Fit an ideal water onset broadened by the Gaussian electron pulse."""
    x = np.asarray(delays_ps, dtype=float)
    y = np.asarray(signal, dtype=float)
    if (x.ndim != 1 or y.shape != x.shape or x.size < 6
            or not np.isfinite(x).all() or not np.isfinite(y).all()):
        raise ValueError("Water-onset fitting requires at least six finite delays")
    order = np.argsort(x)
    x, y = x[order], y[order]
    spacing = np.diff(x)
    if np.any(spacing <= 0):
        raise ValueError("Water-onset delays must be distinct")
    sigma = GAUSSIAN_FWHM_PS / (2 * np.sqrt(2 * np.log(2)))
    if coarse:
        # At 50 ps the Gaussian response is unresolved. Use the best bracket
        # midpoint rather than an arbitrary point somewhere on the plateau.
        candidates = (x[:-1] + x[1:]) / 2
    else:
        # A 50 ps coarse bracket can leave its midpoint 25 ps from the edge.
        # Keep two measured delays on either side while resolving that full bracket.
        guard = max(2 * float(np.median(spacing)), GAUSSIAN_FWHM_PS / 3)
        if x[-1] - x[0] <= 2 * guard:
            raise ValueError("The water-onset window cannot bracket both plateaus")
        candidates = np.linspace(x[0] + guard, x[-1] - guard, 401)
    edge = ndtr((x[None, :] - candidates[:, None]) / sigma)
    edge_mean = edge.mean(axis=1)
    centered_edge = edge - edge_mean[:, None]
    centered_signal = y - y.mean()
    amplitude = (centered_edge @ centered_signal) / np.sum(centered_edge ** 2, axis=1)
    baseline = y.mean() - amplitude * edge_mean
    residuals = y - (baseline[:, None] + amplitude[:, None] * edge)
    rmse = np.sqrt(np.mean(residuals ** 2, axis=1))
    best = int(np.argmin(rmse))
    error = float(rmse[best])
    total = float(np.sqrt(np.mean(centered_signal ** 2)))
    line = np.polyval(np.polyfit(x - x.mean(), y, 1), x - x.mean())
    linear_rmse = float(np.sqrt(np.mean((y - line) ** 2)))
    signal_to_noise = float(abs(amplitude[best]) / max(error, 1e-9))
    if (total <= 1e-9 or abs(amplitude[best]) < 1e-6 or signal_to_noise < 5
            or error >= 0.8 * linear_rmse):
        raise ValueError("No reliable Gaussian-broadened water onset; check the beam and water")
    if not coarse and best in (0, len(candidates) - 1):
        raise ValueError("Water onset is too close to the scan boundary")
    return {
        "arrival_delay_ps": float(candidates[best]),
        "amplitude_od": float(amplitude[best]),
        "baseline_od": float(baseline[best]),
        "residual_rms_od": error,
        "signal_to_noise": signal_to_noise,
        "sample_step_ps": float(np.median(spacing)),
    }


def _read_pass(path, pending, record):
    with h5py.File(path, "r") as source:
        status = source["metadata/run_status"].asstr()[()]
        config = json.loads(source["metadata/config_json"].asstr()[()])
        fingerprint = source["metadata/scan_plan_fingerprint"].asstr()[()]
        expected = pending["plan"]
        counts = source["frame_counts"][:]
        delays = source["delay_ps"][:]
        if (status != "completed" or config.get("mode") != "tango"
                or config.get("sample_name") != pending["sample_name"]
                or config.get("tango_profile", {}).get("diagnostic_dark")
                or config.get("tango_profile", {}).get("reference_quality")
                or (record.get("automatic_faraday") and (
                    config.get("tango_run_plan", {}).get("real_zero_session") != record["session"]
                    or config.get("run_conditions", {}).get("faraday_verified_open") is not True))
                or fingerprint != expected["fingerprint"]
                or not np.array_equal(delays, expected["delays_ps"])
                or not np.array_equal(source["position_mm"][:], expected["positions_mm"])
                or counts.shape != delays.shape or np.any(counts != expected["shots_per_point"])):
            raise ValueError("The completed H5 does not match the authorized calibration pass")
        kinetics = water_kinetics(source["wavelength_nm"][:], source["od"][:], record["wavelength_band_nm"])
        fit = fit_water_onset(delays, kinetics, coarse=pending["stage"] == "coarse")
        return {
            "fit": fit, "estimate_real_zero_ps": expected["real_zero_ps"] + fit["arrival_delay_ps"],
            "run_id": source["metadata/run_id"].asstr()[()],
            "stage": pending["stage"], "scan_plan": expected,
            "dg645": config["tango_run_plan"]["dg645"],
            "hardware_config": config["hardware_config"],
            "tango_profile": config["tango_profile"],
            "frame_counts": counts.tolist(),
            "kinetics_od": kinetics.tolist(),
        }


def _write_manifest(path, record):
    """Keep the previous state readable across a service restart or partial write."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.stem}.", suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(record, handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def bind(api):
    def project_path(folder):
        if not isinstance(folder, str) or not folder.strip():
            raise ValueError("Select the V0 calibration output folder")
        if not api._is_data_path_allowed(folder):
            raise ValueError("Calibration folder is outside the V0 data root")
        directory = api._native_run_directory(folder)
        if directory is None or not directory.is_dir():
            raise ValueError("Select an existing locally mounted V0 output folder")
        return directory.resolve()

    def pending_pass(stage, session, **settings):
        return {**stage_plan(stage, **settings), "sample_name": f"water-real-zero-{session}-{stage}"}

    def session_path(payload):
        if not isinstance(payload, dict):
            raise ValueError("Calibration request must be an object")
        session = payload.get("session")
        if not isinstance(session, str) or not re.fullmatch(r"[0-9a-f]{12}", session):
            raise ValueError("Invalid Real Zero calibration session")
        return project_path(payload.get("folder")) / f"real-zero-{session}.json"

    def read_session(manifest):
        if manifest.is_symlink():
            raise ValueError("Select a calibration manifest stored in the project folder")
        record = json.loads(manifest.read_text(encoding="utf-8"))
        if (record.get("schema") != SCHEMA or record.get("manifest") != manifest.name
                or manifest.name != f'real-zero-{record.get("session")}.json'):
            raise ValueError("Invalid Real Zero manifest")
        return record

    def validate_measurement(session, folder, sample, scan_plan, action, profile):
        manifest = session_path({"folder": folder, "session": session})
        with _manifest_lock:
            record = read_session(manifest)
        pending = record.get("pending")
        if (record.get("status") != "acquiring" or record.get("automatic_faraday") is not True
                or pending is None or sample != pending["sample_name"] or action != "new"
                or pending["plan"]["fingerprint"] != scan_plan.fingerprint
                or profile.get("diagnostic_dark") or profile.get("reference_quality")
                or profile.get("commissioned") is not True):
            raise ValueError("The scan does not match the pending water calibration pass")
        return session

    api.validate_water_calibration_pass = validate_measurement

    @api.pump_probe_v0_api.post("/real-zero/start")
    def start():
        try:
            payload = request.get_json(silent=True) or {}
            if not isinstance(payload, dict) or payload.get("water_and_beam_confirmed") is not True:
                raise ValueError("Confirm water in the beam and electron delivery before calibration")
            directory = project_path(payload.get("folder"))
            session = uuid4().hex[:12]
            name = f"real-zero-{session}.json"
            record = {
                "schema": SCHEMA, "session": session, "manifest": name,
                "sample": "water", "started_at_utc": _now(), "status": "acquiring",
                "wavelength_band_nm": list(WATER_BAND_NM), "fwhm_ps": GAUSSIAN_FWHM_PS,
                "model": "Gaussian-broadened water step, fitted in delay space",
                "passes": [], "pending": pending_pass(
                    "coarse", session, center_ps=payload.get("center_ps", 0.0)),
                "automatic_faraday": True,
            }
            _write_manifest(directory / name, record)
            return jsonify(success=True, **record)
        except (ValueError, OSError) as exc:
            return jsonify(success=False, error=str(exc)), 400

    @api.pump_probe_v0_api.post("/real-zero/advance")
    def advance():
        try:
            payload = request.get_json(silent=True) or {}
            manifest = session_path(payload)
            h5_path = payload.get("h5_path")
            if (not isinstance(h5_path, str) or not api._is_data_path_allowed(h5_path)
                    or api._data_file_suffix(h5_path) != ".h5"):
                raise ValueError("The calibration pass must be a saved H5 in the project folder")
            file_directory = api._native_run_directory(h5_path)
            native = file_directory.resolve() if file_directory is not None else None
            if native is None or native.parent != manifest.parent:
                raise ValueError("The calibration H5 is outside the selected project folder")
            with _manifest_lock:
                record = read_session(manifest)
                if any(entry["h5"] == native.name for entry in record["passes"]):
                    return jsonify(success=True, **record)
                pending = record["pending"]
                if record["status"] != "acquiring" or pending is None:
                    raise ValueError("The calibration is already complete")
                try:
                    result = {**_read_pass(native, pending, record), "h5": native.name}
                    if record["passes"] and any(result[field] != record["passes"][0][field]
                            for field in ("hardware_config", "dg645", "tango_profile")):
                        raise ValueError("Hardware timing or the Andor profile changed between calibration passes")
                    index = STAGES.index(pending["stage"])
                    estimate = result["estimate_real_zero_ps"]
                    next_pass = (pending_pass(STAGES[index + 1], record["session"], center_ps=estimate)
                                 if index + 1 < len(STAGES) else None)
                except (ValueError, OSError, KeyError) as exc:
                    record.update(status="failed", error=str(exc), failed_h5=native.name, finished_at_utc=_now())
                    _write_manifest(manifest, record)
                    return jsonify(success=False, error=str(exc)), 400
                record["passes"].append(result)
                record["pending"] = next_pass
                if next_pass is None:
                    real_zero_ps = round(estimate, 1)
                    record.update(status="completed", finished_at_utc=_now(), real_zero={
                        "real_zero_ps": real_zero_ps, "position_mm": -real_zero_ps * MM_PER_PS,
                        "wavelength_band_nm": record["wavelength_band_nm"], "fwhm_ps": record["fwhm_ps"],
                        "wraparound": {
                            "relative_delay_window_ps": list(FINE_WINDOW_PS),
                            "periodic_folding_applied": False, "period_ps": None,
                        },
                    })
                _write_manifest(manifest, record)
            return jsonify(success=True, **record)
        except (ValueError, OSError, KeyError) as exc:
            return jsonify(success=False, error=str(exc)), 400

    @api.pump_probe_v0_api.post("/real-zero/save")
    def save():
        try:
            manifest = session_path(request.get_json(silent=True) or {})
            with _manifest_lock:
                record = read_session(manifest)
                if record["status"] != "completed":
                    raise ValueError("Only a completed water calibration can be saved")
                project = manifest.parent / "manifest.json"
                if project.exists():
                    stored = json.loads(project.read_text(encoding="utf-8-sig"))
                    if not isinstance(stored, dict):
                        raise ValueError("The daily manifest must be a JSON object")
                else:
                    stored = {"schema": "pyconlyse-v0-test-project-v1", "experiment": "V0 DirectLine pump-probe",
                              "project_directory": str(manifest.parent), "created_utc": _now(), "runs": []}
                zero = {**record["real_zero"], "session": record["session"], "source": manifest.name,
                        "value_ps": record["real_zero"]["real_zero_ps"],
                        "wraparound_ps": record["real_zero"]["wraparound"]["period_ps"],
                        "calibrated_at_utc": record["finished_at_utc"], "saved_at_utc": _now(),
                        "h5_passes": [part["h5"] for part in record["passes"]]}
                stored.update(real_zero=zero, updated_utc=zero["saved_at_utc"])
                _write_manifest(project, stored)
            return jsonify(success=True, project_manifest=str(project), real_zero=zero)
        except (ValueError, OSError, KeyError) as exc:
            return jsonify(success=False, error=str(exc)), 400

    @api.pump_probe_v0_api.post("/real-zero/stop")
    def stop():
        try:
            manifest = session_path(request.get_json(silent=True) or {})
            with _manifest_lock:
                record = read_session(manifest)
                if record["status"] == "acquiring":
                    record.update(status="stopped", finished_at_utc=_now())
                    _write_manifest(manifest, record)
            return jsonify(success=True, **record)
        except (ValueError, OSError, KeyError) as exc:
            return jsonify(success=False, error=str(exc)), 400
