"""Atomic VD2 project provenance and explicit, portable Bruit references. No device access."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path, PureWindowsPath
import tempfile
from uuid import uuid4

from vd2_project_files import (
    BRUIT_SETTINGS, MANIFEST_NAME, MAX_MANIFEST_BYTES, SCHEMA, artifact_file, file_identity,
    fingerprint, is_bruit_id, load_manifest, replace_manifest,
)
from vd2_project_inspection import inspect_project as inspect_project
from vd2_project_writer import project_writer


def now():
    return datetime.now(timezone.utc).isoformat()


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with project_writer(path):
        _publish(path, data)


def _publish(path, data):
    data["updated_at"] = now()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".vd2-manifest-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            if os.fstat(handle.fileno()).st_size > MAX_MANIFEST_BYTES:
                raise ValueError("VD2 manifest exceeds 8 MiB. Previous manifest kept.")
            os.fsync(handle.fileno())
        replace_manifest(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _relative(root, path):
    return Path(path).resolve().relative_to(root.resolve()).as_posix()


class Vd2ProjectManifest:
    @staticmethod
    def verify_bruit_settings(request, machine):
        if request.phase == "BRUIT" or request.reuse_bruit in {"latest", "none", ""}:
            return
        data = load_manifest(Path(request.output_root) / MANIFEST_NAME)
        artifact = data["artifacts"].get(request.reuse_bruit, {})
        if artifact.get("status") != "completed" or (
                request.phase != "FLUORESCENCE" and artifact.get("frames_requested") != request.frames_per_his):
            raise ValueError("Selected Bruit is incomplete or frame settings changed; record a new Bruit")
        old = (artifact.get("machine_before") or {}).get("streak_control", {}).get("values", {})
        current = (machine or {}).get("streak_control", {}).get("values", {})
        for key in BRUIT_SETTINGS:
            if old.get(key) is None or old.get(key) == "" or old[key] != current.get(key):
                raise ValueError(f"Bruit reuse cannot be verified ({key}); record a new Bruit")
        if (machine or {}).get("readout_backend") == "tango":
            previous = artifact.get("machine_before") or {}
            for key in ("readout_backend", "time_calibration", "spectral_calibration"):
                if previous.get(key) != machine.get(key):
                    raise ValueError(f"Bruit reuse cannot be verified ({key}); record a new Bruit")
            old_clock = previous.get("vd2_clock") or {}
            new_clock = machine.get("vd2_clock") or {}
            dark_recording = previous.get("direct_tango") or {}
            old_camera = dark_recording.get("camera") or {}
            new_camera = (machine.get("direct_tango") or {}).get("camera") or {}
            software_dark = (dark_recording.get("phase") == "BRUIT"
                             and old_clock.get("ccd_trigger") == "software"
                             and old_clock.get("trigger_source") == 5)
            if software_dark and any(old_camera.get(key) is None or old_camera[key] != new_camera.get(key)
                                     for key in ("model", "serial", "roi")):
                raise ValueError("Bruit detector identity or ROI changed; record a new Bruit")
            if not software_dark and old_clock.get("nominal_capture_rate_hz") != new_clock.get("nominal_capture_rate_hz"):
                raise ValueError("Bruit trigger rate differs; use a verified software-triggered Bruit or record a new one")

    @staticmethod
    def _noise_candidate(data, request):
        if request.phase == "BRUIT":
            return None
        sample = data["samples"].get(request.run_name, {})
        if sample.get("bruit_reference"):
            return None
        own = sample.get("pending_bruit_reference")
        pending = {key: item for key, item in data["artifacts"].items()
                   if item.get("phase") == "BRUIT" and item.get("status") in {"saved", "processing"}}
        completed = {key: item for key, item in data["artifacts"].items()
                     if item.get("phase") == "BRUIT" and item.get("status") == "completed"}
        reference = request.reuse_bruit
        if own in pending and reference in {"latest", "none", ""}:
            reference = own
        elif reference == "latest":
            if completed:
                reference = max(completed, key=lambda key: completed[key]["completed_at"])
            elif pending:
                reference = max(pending, key=lambda key: pending[key].get("acquisition_completed_at", pending[key]["created_at"]))
        if reference in {"latest", "none", ""}:
            return None
        artifact = completed.get(reference) or pending.get(reference)
        if not artifact:
            raise ValueError("Selected Bruit has not been saved successfully")
        return reference, artifact

    def prepare(self, request):
        root = Path(request.output_root)
        path = root / MANIFEST_NAME
        noise = None
        if request.phase != "BRUIT":
            initial = load_manifest(path) if path.exists() else {"samples": {}, "artifacts": {}}
            noise = self._noise_candidate(initial, request)
            del initial
        # Hashing a large source must not hold the manifest lock needed by the
        # camera worker and other project readers.
        if noise and noise[1]["status"] == "completed":
            artifact_file(root, noise[1])
        root.mkdir(parents=True, exist_ok=True)
        with project_writer(path):
            data = load_manifest(path) if path.exists() else {
                "schema": SCHEMA, "version": 1, "project_id": uuid4().hex,
                "created_at": now(), "project_root_at_creation": str(root),
                "samples": {}, "artifacts": {},
            }
            sample = data["samples"].setdefault(request.run_name, {
                "name": request.run_name, "description": request.sample_description,
                "folder": request.run_name, "phases": {}, "bruit_reference": None,
            })
            if request.repeat_of:
                sample.update(repeat_of=request.repeat_of, repeat_series=request.repeat_series)
            previous = sample["phases"].get(request.phase)
            if request.replaces_artifact and previous != request.replaces_artifact:
                raise ValueError("Current measurement changed after replacement review")
            if request.sample_description:
                sample["description"] = request.sample_description
            bound = sample.get("bruit_reference")
            if request.phase == "FLUORESCENCE":
                # Pin the reviewed project background by ID. Never substitute a
                # later acquisition between the operator prompt and recording.
                origin = data["samples"].get(request.repeat_of, {}) if request.repeat_of else sample
                reference = request.reuse_bruit
                background = data["artifacts"].get(reference, {})
                if (not is_bruit_id(reference) or background.get("phase") != "BRUIT"
                        or background.get("status") != "completed" or origin.get("pending_bruit_reference")
                        or origin.get("bruit_reference") not in (None, reference)
                        or (background.get("sample") != origin.get("name")
                            and background.get("measurement_type") != "fluorescence")):
                    raise ValueError("Select a completed fluorescence Bruit or record a new one")
                artifact_file(root, background, verify=False)
            if (request.phase != "BRUIT" and bound and request.reuse_bruit not in {"latest", "none", "", bound}):
                raise ValueError("Sample already references a different Bruit; choose a new sample name")
            if request.phase != "BRUIT" and not sample.get("bruit_reference"):
                if noise:
                    reference, selected = noise
                    artifact = data["artifacts"].get(reference, {})
                    if artifact.get("status") not in {"completed", "saved", "processing"}:
                        raise ValueError("Selected Bruit failed before this acquisition started")
                    if selected.get("h5") and selected["h5"] != artifact.get("h5"):
                        raise ValueError("Selected Bruit changed while its source was being checked")
                    sample["bruit_reference"] = reference
            identity = uuid4().hex
            from vd2_sample_notes import note_metadata
            data["artifacts"][identity] = {
                **note_metadata(getattr(request, "sample_voice", None)), "sample_description": request.sample_description,
                "id": identity, "sample": request.run_name, "phase": request.phase,
                "measurement_type": "fluorescence" if request.fluorescence else "absorption",
                "status": "planned", "created_at": now(), "frames_requested": request.frames_per_his,
                "his": {"path": _relative(root, request.his_path)},
            }
            if request.replaces_artifact:
                data["artifacts"][identity]["replaces"] = request.replaces_artifact
            if request.phase == "FLUORESCENCE":
                data["artifacts"][identity]["bruit_reference"] = request.reuse_bruit
            # Keep a completed measurement selected until its replacement has
            # passed conversion and its new fingerprints are durably recorded.
            if not previous or data["artifacts"].get(previous, {}).get("status") != "completed":
                sample["phases"][request.phase] = identity
            Path(request.his_path).parent.mkdir(parents=True, exist_ok=not request.reserve_directory)
            _write(path, data)
            return {"manifest_path": str(path), "artifact_id": identity,
                    "sample_name": request.run_name, "bruit_reference": sample["bruit_reference"]}

    def record(self, request, identity, status, **details):
        path = Path(request.output_root) / MANIFEST_NAME
        files, stamps = {}, {}
        if status == "completed":
            for kind in ("his", "h5"):
                source = Path(request.his_path).with_suffix(f".{kind}")
                stamps[source] = file_identity(source.stat())
                files[kind] = {"path": _relative(path.parent, source), **fingerprint(source)}
        with project_writer(path):
            data = load_manifest(path)
            for source, stamp in stamps.items():
                if file_identity(source.stat()) != stamp:
                    raise ValueError(f"VD2 recording changed before updating project history: {source}")
            artifact = data["artifacts"][identity]
            artifact.update(status=status, **details)
            artifact["observed_at"] = now()
            if status == "saved":
                artifact["acquisition_completed_at"] = now()
                if request.phase == "BRUIT":
                    sample = data["samples"][request.run_name]
                    sample["pending_bruit_reference"] = identity
                    bound = data["artifacts"].get(sample.get("bruit_reference"), {})
                    if not bound or bound.get("status") == "failed":
                        # Pin the saved acquisition even before H5 exists.
                        # A failed conversion stays an explicit dependency,
                        # never a reason to substitute unrelated noise.
                        sample["bruit_reference"] = identity
            if status == "completed":
                artifact["completed_at"] = now()
                artifact.update(files)
                artifact["his"]["retained"] = True
                data["samples"][request.run_name]["phases"][request.phase] = identity
                if request.phase == "BRUIT":
                    data["samples"][request.run_name]["bruit_reference"] = identity
            elif status in {"failed", "stopped"} and artifact.get("replaces"):
                sample = data["samples"][request.run_name]
                previous = artifact["replaces"]
                if data["artifacts"].get(previous, {}).get("status") == "completed":
                    if sample["phases"].get(request.phase) == identity:
                        sample["phases"][request.phase] = previous
                    if request.phase == "BRUIT" and sample.get("bruit_reference") == identity:
                        sample["bruit_reference"] = previous
            if status in {"completed", "failed", "stopped"}:
                sample = data["samples"][request.run_name]
                if sample.get("pending_bruit_reference") == identity:
                    sample.pop("pending_bruit_reference", None)
            _write(path, data)

    def record_retention(self, request, identity, cleanup):
        path = Path(request.output_root) / MANIFEST_NAME
        with project_writer(path):
            data = load_manifest(path)
            artifact = data["artifacts"][identity]
            artifact["his"].update(retained=cleanup["source_his_retained"],
                                   cleanup_status=cleanup["source_his_cleanup_status"],
                                   cleanup_observed_at=now())
            if cleanup.get("cleanup_warning"):
                artifact["cleanup_warning"] = cleanup["cleanup_warning"]
            _write(path, data)


def paired_project_record(root, file, result):
    """Use the same portable run evidence for publication and offline review."""
    identity = {"path": _relative(root, file), **fingerprint(file)}
    record = {key: result[key] for key in (
        "job_id", "status", "pairs_recorded", "frames_recorded", "stop_reason", "completed_at",
        "bruit_artifact_id", "first_map_with_electrons", "mode",
    )}
    record["measurement_type"] = "absorption"
    for key in ("machine_before", "machine_after", "sample_description", "voice_note", "photodiode_mode", "photodiode"):
        if result.get(key) is not None:
            record[key] = result[key]
    if result.get("metadata_path"):
        record["metadata"] = _relative(root, Path(result["metadata_path"]))
        record["capture_rate_hz"] = 10
    if result.get("spectral_reference"):
        record["spectral_reference"] = result["spectral_reference"]
    record["h5"] = identity
    return record


def paired_record_state(data, sample_name, record):
    """A retry must match both the job and its evidence across the whole project."""
    target = PureWindowsPath(record["h5"]["path"])
    job = record["job_id"]
    if not isinstance(job, str) or not job.strip():
        raise ValueError("Missing paired job identity")

    def same_path(entry):
        h5 = entry.get("h5") or {}
        if not isinstance(h5, dict) or not isinstance(h5.get("path", ""), str):
            raise ValueError("Invalid project H5 reference")
        return PureWindowsPath(h5.get("path", "")) == target

    if any(same_path(artifact) for artifact in data["artifacts"].values()):
        raise ValueError("Paired H5 already used by another acquisition")
    found = False
    for name, sample in data["samples"].items():
        if name != sample_name and PureWindowsPath(name) == PureWindowsPath(sample_name):
            raise ValueError("Ambiguous paired sample folder")
        runs = sample.get("paired_runs", [])
        if not isinstance(runs, list):
            raise ValueError("Invalid paired project history")
        for entry in runs:
            if not isinstance(entry, dict):
                raise ValueError("Invalid paired project record")
            if entry.get("job_id") != job and not same_path(entry):
                continue
            if (found or name != sample_name or json.dumps(entry, sort_keys=True, allow_nan=False)
                    != json.dumps(record, sort_keys=True, allow_nan=False)):
                raise ValueError("Conflicting paired job or H5 evidence in project history")
            found = True
    return "current" if found else "missing"


def record_paired_project_run(root, sample_name, file, result):
    """Append once, preserving later sample edits on a retry in the same writer."""
    path = root / MANIFEST_NAME
    file = Path(file)
    before = file.stat()
    record = paired_project_record(root, file, result)
    with project_writer(path):
        data = load_manifest(path)
        if file_identity(before) != file_identity(file.stat()):
            raise ValueError("Paired H5 changed while waiting to update project history")
        if paired_record_state(data, sample_name, record) == "current":
            return str(path)
        sample = data["samples"].setdefault(sample_name, {
            "name": sample_name, "folder": sample_name, "description": "", "phases": {}, "bruit_reference": None,
        })
        if result.get("sample_description"):
            sample["description"] = result["sample_description"]
        sample.setdefault("paired_runs", []).append(record)
        _write(path, data)
    return str(path)


def record_project_treatment(provenance, saved, preparation, *, queue_job_id=None):
    path = Path(provenance["manifest_path"])
    # Reading a large DAT must not hold up the recording journal for unrelated samples.
    output = Path(saved["save_path"])
    relative = _relative(path.parent, output)
    stamp = file_identity(output.stat())
    evidence = fingerprint(output)
    with project_writer(path):
        data = load_manifest(path)
        if data["project_id"] != provenance["project_id"]:
            raise ValueError("Project manifest identity changed while treatment was running")
        if stamp != file_identity(output.stat()) or relative != _relative(path.parent, output):
            raise ValueError("Treatment output changed before updating project history")
        record = {"completed_at": now(), "artifact_ids": provenance["artifact_ids"],
                  "dat": {"path": relative, **evidence},
                  "cleaning": preparation.get("cleaned", {})}
        if provenance.get("calc_mode"):
            record["calc_mode"] = provenance["calc_mode"]
        if provenance.get("spectral_reference"):
            record["spectral_reference"] = provenance["spectral_reference"]
        sample = data["samples"][provenance["sample"]]
        history = sample.setdefault("treatments", [])
        if queue_job_id:
            record["queue_job_id"] = queue_job_id
            previous = next((entry for entry in history if entry.get("queue_job_id") == queue_job_id), None)
            if previous is not None:
                if any(previous.get(key) != value for key, value in record.items() if key != "completed_at"):
                    raise ValueError("Treatment job already recorded with different evidence")
                return
        history.append(record)
        _write(path, data)
