"""Interrupt real SQLite + DAT writes in isolated processes, with no camera or network."""

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from typing import Dict, List

import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web/backend")]

from treatment_api_queue_recipes import bind
from treatment_manifest import TREATMENT_MANIFEST_FILE_NAME, record_treatment_manifest
from treatment_network_path import is_smb_path
from treatment_queue_publication import publish_result, reconcile_publication
from treatment_queue_store import TreatmentQueueStore
from treatment_service import TreatmentDataService
from treatment_state_repository import TreatmentStateRepository
from vd2_project_manifest import MANIFEST_NAME, SCHEMA, record_project_treatment


def api_for(folder):
    def allowed(path):
        if not Path(path).resolve().is_relative_to(folder):
            raise ValueError("outside root")
        return str(path)

    api = SimpleNamespace(Path=Path, Dict=Dict, List=List, is_smb_path=is_smb_path,
                          record_treatment_manifest=record_treatment_manifest,
                          record_project_treatment=record_project_treatment,
                          _ensure_within_allowed_root=allowed)
    bind(api)
    return api


def _write(folder, boundary):
    api = api_for(folder)
    repo = TreatmentStateRepository(folder / "jobs.db")
    queue = api.treatment_queue_store = TreatmentQueueStore(repo)
    service = api.treatment_service = TreatmentDataService()
    info = SimpleNamespace(wavelengths=np.array([500., 600.]), timedelays=np.array([1., 2.]), scaling_yunit="ps")
    service._runtimes["job"] = {"result": np.array([[1., 2.], [3., 4.]]), "result_info": info}
    output = {"path": str(folder / "result.dat"), "save_folder": str(folder), "save_file_name": "result.dat"}
    (folder / "result.dat").write_bytes(b"previous")
    project = folder / MANIFEST_NAME
    project.write_text(json.dumps({"schema": SCHEMA, "version": 1, "project_id": "project",
                                  "samples": {"test": {"name": "test", "folder": "test", "phases": {}}},
                                  "artifacts": {}}))
    recipe = {"output": output, "provenance": {"vd2_project": {
        "project_id": "project", "sample": "test", "manifest_path": str(project), "artifact_ids": {},
    }}}
    if boundary == "folder":
        recipe = {"kind": "standard_folder_set", "output": output}

    def stop_after(call):
        def run(*args, **kwargs):
            call(*args, **kwargs)
            os._exit(73)
        return run

    if boundary == "intent":
        queue.checkpoint_publication = stop_after(queue.checkpoint_publication)
    elif boundary == "dat":
        api._save_queued_result = stop_after(api._save_queued_result)
    elif boundary in {"receipt", "folder"}:
        api.record_treatment_manifest = lambda *a, **k: os._exit(73)
    elif boundary == "manifest":
        api.record_treatment_manifest = stop_after(api.record_treatment_manifest)
    elif boundary == "project":
        api.record_project_treatment = stop_after(api.record_project_treatment)
    queue.enqueue("run", recipe)
    queue._drain_jobs("run", lambda job_id, frozen: publish_result(
        api, job_id, frozen, "job", output, {"result_ready": True},
        {"folder_set": {"map_counts": {"ABS": 2}, "map_policy": "all"}}))
    raise RuntimeError(queue.snapshot("run"))


def crash(folder, boundary):
    process = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), str(folder), boundary],
                             cwd=folder, capture_output=True, timeout=30)
    assert process.returncode == 73, process.stderr


def restore(folder, allowed=None):
    api = api_for(allowed or folder)
    # No service or executor is available during startup.
    queue = TreatmentQueueStore(TreatmentStateRepository(folder / "jobs.db"),
                                recover_publication=lambda job: reconcile_publication(api, job))
    snapshot = queue.snapshot("run")
    assert snapshot["pending_count"] == 0 and not snapshot["running"]
    job, = snapshot["jobs"]
    assert "_publication" not in job
    return job


@pytest.mark.parametrize("boundary", ["dat", "receipt", "manifest", "project", "folder"])
def test_restart_finishes_existing_result_once(tmp_path, boundary):
    crash(tmp_path, boundary)
    target = tmp_path / "result.dat"
    before = target.read_bytes(), target.stat().st_mtime_ns
    manifest = tmp_path / TREATMENT_MANIFEST_FILE_NAME
    existing = manifest.read_bytes() if manifest.exists() else None
    job = restore(tmp_path)
    if existing is not None:
        assert manifest.read_bytes() == existing
    assert job["status"] == "completed", job
    assert job == restore(tmp_path)
    assert before == (target.read_bytes(), target.stat().st_mtime_ns)
    assert Path(job["saved"]["archived_output_path"]).read_bytes() == b"previous"
    assert job["saved"]["rows"] == job["saved"]["cols"] == 3
    entry, = json.loads((tmp_path / TREATMENT_MANIFEST_FILE_NAME).read_text())["dat_files"]
    assert entry["workflow"]["queue_job_id"] == job["job_id"]
    assert entry["processing"]["map_counts"] == {"ABS": 2}
    history = json.loads((tmp_path / MANIFEST_NAME).read_text())["samples"]["test"].get("treatments", [])
    if boundary == "folder":
        assert not history and entry["workflow"]["kind"] == "standard_folder_set"
    else:
        treatment, = history
        assert treatment["queue_job_id"] == job["job_id"]


@pytest.mark.parametrize("case", ["changed", "missing", "same_bytes", "outside", "intent"])
def test_restart_never_claims_an_unverified_dat(tmp_path, case):
    crash(tmp_path, "intent" if case == "intent" else "dat")
    target = tmp_path / "result.dat"
    if case == "changed":
        target.write_bytes(b"other writer")
    if case == "missing":
        target.unlink()
    if case == "same_bytes":
        replacement = tmp_path / "other.dat"
        replacement.write_bytes(target.read_bytes())
        replacement.replace(target)
    allowed = tmp_path / "another" if case == "outside" else tmp_path
    job = restore(tmp_path, allowed)
    assert job["status"] == "interrupted" and job["error"]
    assert not (tmp_path / TREATMENT_MANIFEST_FILE_NAME).exists()
    assert (tmp_path / "result_old1_1.dat").read_bytes() == b"previous"


if __name__ == "__main__":
    _write(Path(sys.argv[1]), sys.argv[2])
