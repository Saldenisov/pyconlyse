"""Offline reconciliation of terminal V0 and VD2 H5 metadata. Never replace a file."""

from datetime import datetime
import json
from pathlib import Path

import h5py
import numpy as np

from pump_probe_v0_checkpoint import read_terminal_slots
from pump_probe_v0_run_manifest import build_run_settings, finish_run_settings
from pump_probe_v0_scanplan import build_scan_plan
from pump_probe_v0_storage import V0TangoRunWriter
from vd2_paired_export import paired_metadata
from vd2_paired_recovery import (
    CAMERA_ROWS, SCOPE_ROWS, _check_dark, _check_frame, _check_metadata, _check_sync, _replay,
)
from vd2_paired_request import target_error
from vd2_project_files import file_identity
from vd2_publication import new_artifact
from vd2_waveform_evidence import check_waveform_summary


def _document(raw):
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def _equal(left, right):
    # JSON booleans and numeric counts must not compare equal.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def _timestamp(value):
    if not isinstance(value, str) or (stamp := datetime.fromisoformat(value)).tzinfo is None:
        raise ValueError("Expected an ISO timestamp with time zone")
    return stamp


def _v0_document(h5, path):
    config = _document(h5["metadata/config_json"][()])
    plan = V0TangoRunWriter._stored_plan(h5)
    slots = read_terminal_slots(V0TangoRunWriter, h5, config, plan)
    run_id = slots.parent
    if path.name not in {f"{run_id}.h5", f"{run_id}.h5.partial"}:
        raise ValueError("V0 filename does not match the saved run ID")
    if path.suffix == ".partial" and path.with_suffix("").exists():
        raise ValueError("A final H5 already exists. Inspect that file instead")
    meta = h5["metadata"]
    error = meta["run_error"].asstr()[()]
    last = _document(h5["manifest/events_jsonl"][-1])
    if (last.get("event"), last.get("status"), last.get("error")) != ("run_finished", slots.status, error):
        raise ValueError("V0 terminal event does not match the saved status")
    started = meta["run_started_iso"].asstr()[()]
    _timestamp(started)
    finished = meta["run_finished_iso"].asstr()[()]
    _timestamp(finished)
    settings = build_run_settings(config, plan, run_id, path, started)
    # Regular scans save a null delay list. Reconstruct the axis a settings
    # reload would generate, including the signed zero and repeated points.
    fields = settings["settings"]
    reloaded = build_scan_plan({
        "scan_start_ps": fields["scanStartPs"], "delay_step_ps": fields["delayStepPs"],
        "point_count": fields["pointCount"], "delay_points_ps": fields["delayPointsPs"],
        "real_zero_ps": fields["realZeroPs"], "pulses_per_point": fields["pulsesPerPoint"],
        "calibration_version": plan.calibration_version,
    }, plan.mm_per_ps, plan.stage_min_mm, plan.stage_max_mm)
    if reloaded.fingerprint != plan.fingerprint:
        raise ValueError("V0 settings conflict with the stored scan plan")
    parent = meta["parent_run_id"].asstr()[()] if "parent_run_id" in meta else None
    finish_run_settings(settings, path, slots.status, finished, error,
                        slots.counts.tolist(), parent, slots.next_point, slots.next_shot)
    return path.with_name(f"{run_id}.settings.json"), settings


def _check_vd2_end(path, config, summary, pairs):
    if config.get("guided"):
        expected = f'{config["sample_name"]}.h5'
    else:
        expected = f'Absorption_Base-{summary["job_id"]}.h5'
    if path.name != expected:
        raise ValueError("VD2 filename does not match the saved job or sample")
    reason = summary["stop_reason"]
    limit = config.get("pair_limit")
    if summary["status"] == "stopped":
        allowed = {"operator_stop"}
    elif config["mode"] == "precision":
        allowed = {"precision_reached", "pair_limit"}
    else:
        allowed = {"pair_count_reached"}
    if (reason not in allowed or summary.get("error")
            or (limit is not None and (type(limit) is not int or pairs > limit))
            or (reason in {"pair_limit", "pair_count_reached"} and limit != pairs)):
        raise ValueError("VD2 stop reason or pair limit contradicts the saved recording")


def _vd2_document(h5, path):
    meta = h5["metadata"]
    attrs = meta.attrs
    if (attrs.get("phase") != "PAIRED" or attrs.get("measurement_type") != "absorption"
            or attrs.get("status") not in {"completed", "stopped"} or attrs.get("stop_reason") == "recovered"):
        raise ValueError("Expected a finalized paired VD2 absorption recording")
    machine = _document(attrs["machine_before"])
    if machine.get("readout_backend") != "tango" or attrs.get("camera_sequence_source") != "dcam_framestamp":
        raise ValueError("Only direct Tango paired recordings have this JSON sidecar")
    summary = _document(attrs["summary"])
    _timestamp(summary["completed_at"])
    pairs = meta["committed_pairs"][()]
    if not isinstance(pairs, np.integer) or pairs < 1:
        raise ValueError("Invalid committed pair count")
    pairs = int(pairs)
    committed = 2 * pairs
    n = summary["frames_recorded"]
    has_tail = attrs["status"] == "stopped" and n == committed + 1
    if (summary["active"] is not False or summary["status"] != attrs["status"]
            or not isinstance(summary["job_id"], str) or not summary["job_id"].strip()
            or type(summary["pairs_recorded"]) is not int or type(summary["frames_recorded"]) is not int
            or Path(summary["h5_path"]).name != path.name
            or summary["bruit_artifact_id"] != attrs["bruit_artifact_id"]
            or summary["pairs_recorded"] != pairs or attrs["pair_count"] != pairs
            or (n != committed and not has_tail) or attrs["frame_count"] != n
            or any(len(h5[name]) != n or h5[name].ndim != (3 if name == "raw_data" else 1)
                   for name in (*CAMERA_ROWS, "raw_sha256"))):
        raise ValueError("VD2 summary does not match the committed recording")
    shape = h5["raw_data"].shape[1:]
    if len(shape) != 2 or not all(0 < size <= 8192 for size in shape):
        raise ValueError("Invalid detector geometry")
    config = _check_metadata(h5, shape)
    _check_vd2_end(path, config, summary, pairs)
    reference = _document(attrs["spectral_reference"]) if "spectral_reference" in attrs else None
    fixed = ("sample_name", "mode", "first_map_with_electrons", "method", "band", "delay_range",
             "precision_axis", "pair_limit", "trigger_source", "photodiode_mode")
    if (any(not _equal(config.get(key), summary.get(key)) for key in fixed)
            or config.get("sample_description", "") != summary.get("sample_description", "")
            or not _equal(reference, summary.get("spectral_reference"))):
        raise ValueError("VD2 summary conflicts with the acquisition settings")
    if config["mode"] == "precision":
        # set_target can legitimately change this one field during a precision run.
        target_error(summary["target_mod"])
    elif not _equal(config.get("target_mod"), summary.get("target_mod")):
        raise ValueError("VD2 fixed-run target changed")
    traces = _check_sync(h5, n, config, allow_unpaired_tail=has_tail)
    if "oscilloscope" in h5:
        group = h5["oscilloscope"]
        if any(len(group.get(key, ())) != traces for key in SCOPE_ROWS):
            raise ValueError("Unexpected trailing WaveSurfer traces")
        if group.attrs.get("status") == "complete" and traces != n:
            raise ValueError("Missing WaveSurfer traces in a complete recording")
    check_waveform_summary(h5, config, summary, traces, n)
    if has_tail:
        # A stop after ABS or BASE preserves this frame but never adds it to OD.
        _check_frame(h5["raw_data"][committed], committed, h5["raw_sha256"])
    background = _check_dark(h5, path.parent, shape)
    analysis = _replay(h5, committed, config, background)
    if (not np.array_equal(h5["valid_pair_count"][...], analysis.valid_count)
            or not np.array_equal(h5["paired_od"][...], analysis.map(), equal_nan=True)):
        raise ValueError("VD2 final OD or valid counts disagree with RAW")
    return path.with_suffix(".json"), paired_metadata(path, summary, machine)


def _matches(existing, expected):
    if _equal(existing, expected):
        return True
    # Older VD2 sidecars predate the optional diode summary.
    if (expected.get("measurement") == "paired_absorption_base" and not expected.get("photodiode")
            and expected.get("photodiode_mode") != "auto"
            and _equal(existing, {k: v for k, v in expected.items() if k not in ("photodiode", "photodiode_mode")})):
        return True
    # Older V0 writers timestamped the settings file after closing the H5.
    if "run" in expected and isinstance(existing.get("run"), dict) and existing["run"].get("finished_utc"):
        finished = expected["run"]["finished_utc"]
        if _timestamp(existing["run"]["finished_utc"]) < _timestamp(finished):
            return False
        run = {**existing["run"], "finished_utc": finished}
        return _equal({**existing, "run": run}, expected)
    return False


def _sidecar_stamp(path):
    if path.is_symlink():
        raise ValueError("Linked recording sidecar")
    try:
        return file_identity(path.stat())
    except FileNotFoundError:
        return None


def reconcile_metadata(source, *, publish=False, check_project=False):
    """Inspect by default. Write only a new sibling after verifying the H5."""
    if check_project and publish:
        raise ValueError("Project review is read-only")
    path = Path(source).resolve(strict=True)
    if check_project and path.as_posix().startswith("//"):
        raise ValueError("Use a local project copy for review")
    if not path.name.endswith((".h5", ".h5.partial")):
        raise ValueError("Select an H5 recording")
    before = path.stat()
    with h5py.File(path, "r") as h5:
        v0 = "metadata/tango_profile_fingerprint" in h5
        target, expected = (_v0_document if v0 else _vd2_document)(h5, path)
        state = "missing"
        observed = {target: _sidecar_stamp(target)} if check_project else {}
        if target.exists():
            current = _document(target.read_text(encoding="utf-8"))
            if _matches(current, expected):
                state = "current"
            elif v0 and isinstance(current.get("run"), dict) and current["run"].get("status") == "in_progress":
                run_id = expected["run"]["id"]
                original = {key: expected["run"][key] for key in ("id", "started_utc")}
                names = {path.name, f"{run_id}.h5.partial"}
                original.update(status="in_progress", checkpoint=current["run"].get("checkpoint"))
                if original["checkpoint"] not in names or not _equal(current, {**expected, "run": original}):
                    raise ValueError("V0 in-progress settings differ from the H5")
                # Keep the source settings even if another writer is finishing.
                target = path.with_name(f"{run_id}.recovered.settings.json")
                state = "stale"
                if check_project:
                    observed[target] = _sidecar_stamp(target)
                if target.exists():
                    if not _matches(_document(target.read_text(encoding="utf-8")), expected):
                        raise ValueError("Conflicting recovered settings already exist")
                    state = "current"
            else:
                raise ValueError("Existing metadata conflicts with the H5")
        if check_project:
            from recording_project_review import review_project
            review = review_project(h5, path, target, expected, state)
            if (not before.st_ino or file_identity(before) != file_identity(path.stat())
                    or any(_sidecar_stamp(item) != stamp for item, stamp in observed.items())):
                raise ValueError("Recording or sidecar changed during project review")
        if publish and state != "current":
            with new_artifact(target) as staged:
                staged.write_text(json.dumps(expected, indent=2, allow_nan=False, ensure_ascii=False) + "\n",
                                  encoding="utf-8")
                after = path.stat()
                if (not before.st_ino
                        or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                           (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
                    raise ValueError("Recording changed during verification")
            state = "created"
    report = {"recording": str(path), "experiment": "V0" if v0 else "VD2", "sidecar": str(target), "state": state}
    if check_project:
        report["project_review"] = review
    return report
