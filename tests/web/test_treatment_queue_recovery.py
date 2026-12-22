"""Interrupt real SQLite + DAT writes in isolated processes, with no camera or network."""

from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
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

import treatment_api_queue_recipes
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
    treatment_api_queue_recipes.bind(api)
    return api


def _worker_import(path):
    import treatment_api

    return treatment_api._ensure_readable_treatment_file(path), treatment_api.treatment_queue_store.durable


def test_spawned_worker_import_leaves_live_queue_untouched(tmp_path, monkeypatch):
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    monkeypatch.setenv("PYCONLYSE_TREATMENT_STATE_DB", str(repo.path))
    monkeypatch.setenv("PYCONLYSE_TREATMENT_ROOT", str(tmp_path))
    source = tmp_path / "input.dat"
    source.write_bytes(b"synthetic input")
    queue = TreatmentQueueStore(repo)
    queue.enqueue("run", {"label": "active"})

    def execute(_job_id, _recipe):
        before = repo.load_queues()
        assert before["run"][0][0]["status"] == "running"
        with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as workers:
            worker_state = workers.submit(_worker_import, str(source)).result(timeout=30)
        assert repo.load_queues() == before
        assert worker_state == (str(source), False)
        return {}

    queue._drain_jobs("run", execute)
    job, = queue.snapshot("run")["jobs"]
    assert job["status"] == "completed", job["error"]


@pytest.mark.parametrize("copy_fallback", [
    False,
    pytest.param(True, marks=pytest.mark.skipif(os.name != "nt", reason="Windows no-replace rename")),
])
def test_local_archive_never_replaces_an_existing_backup(tmp_path, monkeypatch, copy_fallback):
    if copy_fallback:
        def unsupported(*_):
            raise OSError("Hard links unavailable")

        monkeypatch.setattr(os, "link", unsupported)

    output = tmp_path / "result.dat"
    output.write_bytes(b"original")
    existing = tmp_path / "result_old1_1.dat"
    existing.write_bytes(b"older")
    with pytest.raises(FileExistsError):
        treatment_api_queue_recipes._archive_local_dat(output, existing)
    assert existing.read_bytes() == b"older"

    backup = tmp_path / "result_old1_2.dat"
    treatment_api_queue_recipes._archive_local_dat(output, backup)
    assert backup.read_bytes() == output.read_bytes() == b"original"
    assert set(tmp_path.iterdir()) == {output, existing, backup}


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
    elif boundary == "backup":
        treatment_api_queue_recipes._archive_local_dat = stop_after(treatment_api_queue_recipes._archive_local_dat)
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


@pytest.mark.parametrize("boundary", ["intent", "backup"])
def test_crash_before_rename_keeps_previous_dat_at_original_location(tmp_path, boundary):
    crash(tmp_path, boundary)
    target = tmp_path / "result.dat"
    assert target.read_bytes() == b"previous"
    assert restore(tmp_path)["status"] == "interrupted"
    assert target.read_bytes() == b"previous"
    assert not (tmp_path / TREATMENT_MANIFEST_FILE_NAME).exists()
    backup = tmp_path / "result_old1_1.dat"
    if boundary == "backup":
        assert backup.read_bytes() == b"previous"
    else:
        assert not backup.exists()


@pytest.mark.parametrize("case", ["changed", "missing", "same_bytes", "outside"])
def test_restart_never_claims_an_unverified_dat(tmp_path, case):
    crash(tmp_path, "dat")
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


def _record_result(folder, name, job_id):
    record_treatment_manifest(
        {"save_path": str(folder / name), "bytes": 8},
        session_state={"save_folder": str(folder)},
        workflow={"kind": "queue_recipe", "queue_job_id": job_id},
    )


@pytest.mark.parametrize("changed", ["result.dat", "sibling.dat"])
def test_restart_only_replaces_the_original_dat_entry(tmp_path, changed):
    _record_result(tmp_path, "result.dat", "previous")
    crash(tmp_path, "dat")
    _record_result(tmp_path, changed, "another-job")
    manifest = tmp_path / TREATMENT_MANIFEST_FILE_NAME
    before = manifest.read_bytes()
    job = restore(tmp_path)
    if changed == "result.dat":
        assert job["status"] == "interrupted" and "manifest entry changed" in job["error"]
        assert manifest.read_bytes() == before
        assert "treatments" not in json.loads((tmp_path / MANIFEST_NAME).read_text())["samples"]["test"]
    else:
        assert job["status"] == "completed", job
        entries = json.loads(manifest.read_text())["dat_files"]
        assert {entry["dat_file"]: entry["workflow"]["queue_job_id"] for entry in entries} == {
            "result.dat": job["job_id"], "sibling.dat": "another-job",
        }


def _service_import(folder, code="import treatment_api", *, root_base=None):
    env = dict(os.environ, PYCONLYSE_TREATMENT_ROOT_BASE=str(root_base or folder),
               PYCONLYSE_TREATMENT_ROOT=str(folder), PYCONLYSE_ALLOWED_ROOT=str(folder),
               PYCONLYSE_TREATMENT_STATE_DB=str(folder / "jobs.db"),
               PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / "web/backend")]))
    return subprocess.run([sys.executable, "-B", "-c", code], env=env, cwd=folder,
                          capture_output=True, timeout=60)


def test_second_service_cannot_recover_until_owner_process_exits(tmp_path):
    owner = _service_import(tmp_path, """
import os, subprocess, sys
import treatment_api
queue = treatment_api.treatment_queue_store
job = queue.enqueue("run", {"label": "active"})
queue.update_job(job["job_id"], status="running")
other = subprocess.run([sys.executable, "-B", "-c", "import treatment_api"], capture_output=True, timeout=30)
assert other.returncode and b"exclusive treatment queue ownership" in other.stderr, other.stderr
assert treatment_api._state_repository.load_queues()["run"][0][0]["status"] == "running"
os._exit(73)
""")
    assert owner.returncode == 73, owner.stderr
    process = _service_import(tmp_path)
    assert process.returncode == 0, process.stderr
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    assert repo.load_queues()["run"][0][0]["status"] == "interrupted"


def test_recovery_waits_for_the_same_saved_root_and_rechecks_evidence(tmp_path):
    crash(tmp_path, "dat")
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    repo.save_setting("allowed_root", str(tmp_path))
    manifest = tmp_path / TREATMENT_MANIFEST_FILE_NAME
    target = tmp_path / "result.dat"
    before = target.read_bytes(), target.stat().st_mtime_ns
    # The configured root is temporarily outside the allowed bases. The fallback
    # still admits the DAT, so record any attempt to read it before authorization.
    process = _service_import(tmp_path, """
import treatment_queue_publication
def unexpected_read(*args):
    raise AssertionError("DAT accessed before root restoration")
treatment_queue_publication._identity = unexpected_read
import treatment_api
""", root_base=tmp_path / "unavailable")
    assert process.returncode == 0, process.stderr
    pending, = repo.load_queues()["run"][0]
    assert pending["status"] == "interrupted" and "Cannot restore the treatment root" in pending["error"]
    assert not manifest.exists()

    repo.save_setting("allowed_root", str(tmp_path.parent))
    process = _service_import(tmp_path, root_base=tmp_path.parent)
    assert process.returncode == 0, process.stderr
    assert repo.load_queues()["run"][0] == [pending] and not manifest.exists()

    repo.save_setting("allowed_root", str(tmp_path))
    process = _service_import(tmp_path)
    assert process.returncode == 0, process.stderr
    completed, = repo.load_queues()["run"][0]
    assert completed["status"] == "completed" and "_publication" not in completed
    assert (target.read_bytes(), target.stat().st_mtime_ns) == before
    assert json.loads(manifest.read_text())["dat_files"][0]["workflow"]["queue_job_id"] == completed["job_id"]


@pytest.mark.parametrize("valid_root", [True, False])
def test_main_process_import_restores_root_before_publication(tmp_path, valid_root):
    crash(tmp_path, "dat")
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    repo.save_setting("allowed_root", str(tmp_path if valid_root else tmp_path / "missing"))
    # A fallback root may admit this DAT even when the operator's root is unavailable.
    fallback = tmp_path / "unrelated" if valid_root else tmp_path
    env = dict(os.environ, PYCONLYSE_TREATMENT_ROOT_BASE=str(tmp_path),
               PYCONLYSE_TREATMENT_ROOT=str(fallback), PYCONLYSE_ALLOWED_ROOT=str(fallback),
               PYCONLYSE_TREATMENT_STATE_DB=str(repo.path),
               PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / "web/backend")]))
    target = tmp_path / "result.dat"
    before = target.read_bytes(), target.stat().st_mtime_ns
    process = subprocess.run([sys.executable, "-B", "-c", "import treatment_api"], env=env,
                             cwd=tmp_path, capture_output=True, timeout=30)
    assert process.returncode == 0, process.stderr
    job, = repo.load_queues()["run"][0]
    assert (target.read_bytes(), target.stat().st_mtime_ns) == before
    manifest = tmp_path / TREATMENT_MANIFEST_FILE_NAME
    history = json.loads((tmp_path / MANIFEST_NAME).read_text())["samples"]["test"].get("treatments", [])
    if valid_root:
        assert job["status"] == "completed", job.get("error")
        assert json.loads(manifest.read_text())["dat_files"][0]["workflow"]["queue_job_id"] == job["job_id"]
        assert [entry["queue_job_id"] for entry in history] == [job["job_id"]]
    else:
        assert job["status"] == "interrupted" and "Cannot restore the treatment root" in job["error"]
        assert not manifest.exists() and not history


def test_repeated_restart_never_rewrites_the_dat_or_existing_receipts(tmp_path):
    crash(tmp_path, "dat")
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    target = tmp_path / "result.dat"
    before = target.read_bytes(), target.stat().st_mtime_ns
    job, = repo.load_queues()["run"][0]

    crash(tmp_path, "recover-folder")
    folder = tmp_path / TREATMENT_MANIFEST_FILE_NAME
    folder_receipt = folder.read_bytes()
    assert json.loads(folder_receipt)["dat_files"][0]["workflow"]["queue_job_id"] == job["job_id"]
    project = tmp_path / MANIFEST_NAME
    assert "treatments" not in json.loads(project.read_bytes())["samples"]["test"]

    crash(tmp_path, "recover-project")
    project_receipt = project.read_bytes()
    history = json.loads(project_receipt)["samples"]["test"]["treatments"]
    assert [entry["queue_job_id"] for entry in history] == [job["job_id"]]
    assert repo.load_queues()["run"][0] == [job]

    assert restore(tmp_path)["status"] == "completed"
    assert folder.read_bytes() == folder_receipt
    assert project.read_bytes() == project_receipt
    assert (target.read_bytes(), target.stat().st_mtime_ns) == before


def _interrupt_recovery(folder, boundary):
    api = api_for(folder)
    repo = TreatmentStateRepository(folder / "jobs.db")
    if boundary == "recover-folder":
        api.record_project_treatment = lambda *a, **k: os._exit(73)
    elif boundary == "recover-project":
        def before_commit(session, jobs, discarded):
            assert jobs[0]["status"] == "completed", jobs[0].get("error")
            os._exit(73)

        repo.save_queue = before_commit
    TreatmentQueueStore(repo, recover_publication=lambda job: reconcile_publication(api, job))
    raise AssertionError("Recovery did not reach the requested interruption")


if __name__ == "__main__":
    work = _interrupt_recovery if sys.argv[2].startswith("recover-") else _write
    work(Path(sys.argv[1]), sys.argv[2])
