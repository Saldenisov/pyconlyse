"""Cross-process journal races, using only private files and synthetic receipts."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import errno
from pathlib import Path
import subprocess
import sys
import time

import pytest

BACKEND = Path(__file__).resolve().parents[2] / "web/backend"
sys.path.insert(0, str(BACKEND))
import vd2_project_manifest as project
import vd2_project_writer as writer


def create_project(folder):
    manifest = folder / project.MANIFEST_NAME
    project._write(manifest, {
        "schema": project.SCHEMA, "version": 1, "project_id": "test",
        "samples": {"A": {"name": "A", "folder": "A", "phases": {}}}, "artifacts": {},
    })
    for name in ("first", "second"):
        (folder / (name + ".dat")).write_bytes(name.encode())
    return manifest


def record(manifest, job="second"):
    project.record_project_treatment(
        dict(manifest_path=manifest, project_id="test", sample="A", artifact_ids={}),
        dict(save_path=manifest.with_name(job + ".dat")), {}, queue_job_id=job,
    )


CHILD = """
import os, sys
from pathlib import Path
import vd2_project_manifest as project
manifest = Path(sys.argv[1])
publish = project._write
def hold(path, data):
    path.with_name("staged").touch()
    command = sys.stdin.readline().strip()
    if command != "publish":
        os._exit(7)
    publish(path, data)
project._write = hold
project.record_project_treatment(
    dict(manifest_path=manifest, project_id="test", sample="A", artifact_ids={}),
    dict(save_path=manifest.with_name("first.dat")), {}, queue_job_id="first",
)
"""


@contextmanager
def staged_receipt(manifest):
    with subprocess.Popen([sys.executable, "-B", "-c", CHILD, str(manifest)], cwd=BACKEND,
                          stdin=subprocess.PIPE, text=True) as child:
        try:
            deadline = time.monotonic() + 10
            while not manifest.with_name("staged").exists():
                assert child.poll() is None and time.monotonic() < deadline
                time.sleep(0.01)
            yield child
        finally:
            if child.poll() is None:
                child.stdin.close()
                child.wait(timeout=10)


def test_second_process_reloads_history_after_the_first_commit(tmp_path, monkeypatch):
    manifest = create_project(tmp_path)
    lock = writer._try_lock
    with staged_receipt(manifest) as child:
        def release_after_contention(handle):
            try:
                lock(handle)
            except OSError:
                child.stdin.write("publish\n")
                child.stdin.flush()
                assert child.wait(timeout=10) == 0
                raise

        monkeypatch.setattr(writer, "_try_lock", release_after_contention)
        record(manifest)
        assert child.poll() == 0
    record(manifest)  # Identical receipt after a retry is a no-op.
    history = project.load_manifest(manifest)["samples"]["A"]["treatments"]
    assert [item["queue_job_id"] for item in history] == ["first", "second"]


def test_crash_releases_lock_and_timeout_preserves_previous_manifest(tmp_path, monkeypatch):
    manifest = create_project(tmp_path)
    before = manifest.read_bytes()
    with staged_receipt(manifest) as child:
        with monkeypatch.context() as settings:
            settings.setattr(writer, "WRITER_TIMEOUT", 0.05)
            with pytest.raises(TimeoutError, match="project writer busy"):
                record(manifest)
        assert manifest.read_bytes() == before
        assert project.load_manifest(manifest)["project_id"] == "test"
        assert not list(tmp_path.glob(".vd2-manifest-*.tmp"))
        child.stdin.write("crash\n")
        child.stdin.flush()
        assert child.wait(timeout=10) == 7
    record(manifest)
    history = project.load_manifest(manifest)["samples"]["A"]["treatments"]
    assert [item["queue_job_id"] for item in history] == ["second"]


def test_other_projects_and_readers_keep_making_progress(tmp_path, monkeypatch):
    first = create_project(tmp_path / "one")
    second = create_project(tmp_path / "two")
    monkeypatch.setattr(writer, "WRITER_TIMEOUT", 0.2)
    with ThreadPoolExecutor(max_workers=2) as pool, writer.project_writer(first):
        waiting = pool.submit(record, first)
        pool.submit(record, second).result(timeout=3)
        assert project.load_manifest(first)["samples"]["A"].get("treatments") is None
        with pytest.raises(TimeoutError):
            waiting.result(timeout=3)
        record(first)  # A nested publication on the owning thread must not deadlock.
    assert writer.LOCK_NAME in {p.name for p in first.parent.iterdir()}


def test_storage_error_is_not_treated_as_contention(tmp_path, monkeypatch):
    manifest = create_project(tmp_path)
    before = manifest.read_bytes()

    def fail(handle):
        raise OSError(errno.EIO, "cannot acquire file lock")

    monkeypatch.setattr(writer, "_try_lock", fail)
    with pytest.raises(OSError, match="cannot acquire file lock"):
        record(manifest)
    assert manifest.read_bytes() == before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows handle sharing")
def test_windows_reader_can_finish_before_atomic_replace(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import vd2_project_files as files

    manifest = create_project(tmp_path)
    pauses = []
    with manifest.open("rb") as reader:
        def release(seconds):
            pauses.append(seconds)
            reader.close()

        monkeypatch.setattr(files, "time", SimpleNamespace(monotonic=time.monotonic, sleep=release))
        record(manifest)
    assert len(pauses) == 1
    assert len(project.load_manifest(manifest)["samples"]["A"]["treatments"]) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows handle sharing")
def test_windows_persistent_sharing_error_cannot_overwrite_history(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import vd2_project_files as files

    manifest = create_project(tmp_path)
    original = manifest.read_bytes()
    clock = [0.]

    def expire(_):
        clock[0] += 1

    monkeypatch.setattr(files, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=expire))
    with manifest.open("rb"), pytest.raises(PermissionError):
        record(manifest)
    assert clock[0] == 1
    assert manifest.read_bytes() == original
    assert not list(tmp_path.glob(".vd2-manifest-*.tmp"))


def test_manifest_changed_in_place_during_read_is_rejected(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import vd2_project_files as files

    manifest = create_project(tmp_path)
    size = manifest.stat().st_size
    with monkeypatch.context() as settings:
        settings.setattr(files.os, "fstat", lambda fd: SimpleNamespace(st_size=size - 1))
        with pytest.raises(ValueError, match="changed while reading"):
            project.load_manifest(manifest)


def test_stage_cannot_publish_stale_his_while_fingerprinting_h5(tmp_path, monkeypatch):
    from vd2_measurement_protocol import PhaseRequest

    his = tmp_path / "sample" / "BRUIT.his"
    request = PhaseRequest("BRUIT", 4, str(tmp_path), "sample", str(his))
    journal = project.Vd2ProjectManifest()
    identity = journal.prepare(request)["artifact_id"]
    his.write_bytes(b"raw")
    his.with_suffix(".h5").write_bytes(b"converted")
    journal.record(request, identity, "saved")
    fingerprint = project.fingerprint

    def change_first_file(path):
        if path.suffix == ".h5":
            his.write_bytes(b"changed while reading the H5")
        return fingerprint(path)

    monkeypatch.setattr(project, "fingerprint", change_first_file)
    with pytest.raises(ValueError, match="recording changed"):
        journal.record(request, identity, "completed")
    row = project.load_manifest(tmp_path / project.MANIFEST_NAME)["artifacts"][identity]
    assert row["status"] == "saved" and "h5" not in row
