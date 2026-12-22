"""Review missing paired runs and retry local publications without lost updates."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

import h5py
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web/backend"), str(Path(__file__).parent)]

from test_recording_metadata_recovery import _v0, _vd2
from recording_metadata_recovery import reconcile_metadata
import recording_project_review as review
import vd2_project_manifest as project


def _setup(root, **kwargs):
    path = _vd2(root, folder_name="signal", **kwargs)
    with h5py.File(path) as h5:
        attrs = h5["metadata"].attrs
        dark = json.loads(attrs["bruit_artifact"])
        result = json.loads(attrs["summary"])
        result["machine_before"] = json.loads(attrs["machine_before"])
    manifest = root / project.MANIFEST_NAME
    project._write(manifest, {
        "schema": project.SCHEMA, "version": 1, "project_id": "lab",
        "samples": {"signal": {"name": "signal", "folder": "signal", "phases": {"BRUIT": "dark-1"}}},
        "artifacts": {"dark-1": {"id": "dark-1", "sample": "signal", "phase": "BRUIT",
                                 "status": "completed", "h5": dark}},
    })
    return path, manifest, result


def _review(path):
    return reconcile_metadata(path, check_project=True)["project_review"]


def _snapshot(root):
    return {f: f.read_bytes() for f in root.rglob("*") if f.is_file()}


@pytest.mark.parametrize("guided,sidecar", [(True, False), (False, True)])
def test_review_matches_live_writer_without_writing(tmp_path, guided, sidecar):
    path, manifest, result = _setup(tmp_path, guided=guided)
    if sidecar:
        result["metadata_path"] = reconcile_metadata(path, publish=True)["sidecar"]
    before = _snapshot(tmp_path)
    report = _review(path)
    assert report["state"] == "missing" and report["project_id"] == "lab"
    assert before == _snapshot(tmp_path)
    project.record_paired_project_run(tmp_path, "signal", path, result)
    runs = project.load_manifest(manifest)["samples"]["signal"]["paired_runs"]
    assert runs == [report["candidate"]]
    before = _snapshot(tmp_path)
    assert _review(path) == {"state": "current", "project_id": "lab", "job_id": "test", "sample": "signal"}
    assert before == _snapshot(tmp_path)


def test_cli_settings_are_independent_of_real_zero(tmp_path):
    path = _v0(tmp_path)
    (tmp_path / "manifest.json").write_text("reserved for real zero")
    before = _snapshot(tmp_path)
    cli = [sys.executable, "-B", str(ROOT / "scripts/recover_recording_metadata.py"), str(path), "--check-project"]
    report = json.loads(subprocess.check_output(cli))["project_review"]
    assert report["state"] == "settings_only" and report["run_id"] == "run"
    assert report["settings"]["pulsesPerPoint"] == 2
    assert subprocess.run([*cli, "--publish"], capture_output=True).returncode == 2
    with pytest.raises(ValueError, match="read-only"):
        reconcile_metadata(path, publish=True, check_project=True)
    assert before == _snapshot(tmp_path)


def test_retries_preserve_newer_sample_notes_and_timestamp(tmp_path):
    path, manifest, result = _setup(tmp_path)
    project.record_paired_project_run(tmp_path, "signal", path, result)
    data = project.load_manifest(manifest)
    data["samples"]["signal"]["description"] = "newer"
    project._write(manifest, data)
    before = _snapshot(tmp_path)
    project.record_paired_project_run(tmp_path, "signal", path, result)
    assert before == _snapshot(tmp_path)


def test_concurrent_retries_keep_other_jobs(tmp_path):
    path, manifest, result = _setup(tmp_path)
    other = path.with_name("another.h5")
    other.write_bytes(b"other run")
    def publish(i):
        item = path if i % 2 else other
        job = "test" if i % 2 else "another"
        return project.record_paired_project_run(tmp_path, "signal", item, dict(result, job_id=job))
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert set(pool.map(publish, range(16))) == {str(manifest)}
    runs = project.load_manifest(manifest)["samples"]["signal"]["paired_runs"]
    assert sorted(run["job_id"] for run in runs) == ["another", "test"]


@pytest.mark.parametrize("conflict", ["job", "path", "changed", "duplicate", "reserved", "case", "count"])
def test_conflicting_evidence_cannot_be_retried_or_proposed(tmp_path, conflict):
    path, manifest, result = _setup(tmp_path)
    data = project.load_manifest(manifest)
    record = project.paired_project_record(tmp_path, path, result)
    runs = data["samples"]["signal"].setdefault("paired_runs", [])
    runs.append(record)
    if conflict == "job":
        record["h5"]["path"] = "other.h5"
    elif conflict == "path":
        record["job_id"] = "other"
    elif conflict == "case":
        record["job_id"] = "other"
        record["h5"]["path"] = "SIGNAL\\Signal.H5"
    elif conflict == "changed":
        record["h5"]["sha256"] = "wrong"
    elif conflict == "duplicate":
        runs.append(record)
    elif conflict == "count":
        record["pairs_recorded"] = True
    else:
        data["artifacts"]["other"] = dict(data["artifacts"]["dark-1"], id="other", h5=record["h5"])
    project._write(manifest, data)
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="Conflicting|already used"):
        _review(path)
    with pytest.raises(ValueError, match="Conflicting|already used"):
        project.record_paired_project_run(tmp_path, "signal", path, result)
    assert before == _snapshot(tmp_path)


@pytest.mark.parametrize("conflict", ["dark", "final", "voice", "folder"])
def test_project_requires_matching_settings_notes_and_bruit(tmp_path, conflict):
    voice = {"mime": "audio/ogg", "transcript": "water", "data": "T2dnUw=="}
    path, manifest, result = _setup(tmp_path, voice=voice)
    if conflict == "dark":
        data = project.load_manifest(manifest)
        data["artifacts"]["dark-1"]["h5"]["sha256"] = "wrong"
        project._write(manifest, data)
    elif conflict == "folder":
        wrong = _vd2(tmp_path)
        with pytest.raises(ValueError, match="sample folder"):
            _review(wrong)
        return
    else:
        with h5py.File(path, "r+") as h5:
            group = h5["metadata"]
            group.attrs["sample_description"] = "new"
            group.attrs["machine_after"] = json.dumps(result["machine_before"])
        candidate = _review(path)["candidate"]
        assert candidate["sample_description"] == "new"
        assert candidate["voice_note"]["transcript"] == "water" and "data" not in candidate["voice_note"]
        with h5py.File(path, "r+") as h5:
            if conflict == "voice":
                h5["metadata/voice_note"][0] = 0
            else:
                h5["metadata"].attrs["machine_after"] = "{}"
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="Bruit|digest|Final VD2"):
        _review(path)
    assert before == _snapshot(tmp_path)


@pytest.mark.parametrize("changed", ["manifest", "sidecar"])
def test_concurrent_publication_invalidates_proposal(tmp_path, monkeypatch, changed):
    path, manifest, _ = _setup(tmp_path)
    original = review.paired_project_record
    def raced(*args):
        result = original(*args)
        if changed == "manifest":
            project._write(manifest, project.load_manifest(manifest))
        else:
            path.with_suffix(".json").write_text("{}")
        return result
    monkeypatch.setattr(review, "paired_project_record", raced)
    with pytest.raises(ValueError, match="changed during project review"):
        _review(path)
    assert "paired_runs" not in project.load_manifest(manifest)["samples"]["signal"]


@pytest.mark.parametrize("replace", [False, True])
def test_dat_hash_allows_acquisition_and_detects_replacement(tmp_path, monkeypatch, replace):
    path, manifest, result = _setup(tmp_path)
    output = tmp_path / "test.dat"
    output.write_bytes(b"first")
    provenance = {"manifest_path": str(manifest), "project_id": "lab",
                  "sample": "signal", "artifact_ids": {}}
    fingerprint = project.fingerprint

    def during_hash(source):
        evidence = fingerprint(source)
        if source == output:
            other = pool.submit(project.record_paired_project_run, tmp_path, "signal", path, result)
            assert other.result(timeout=5) == str(manifest)
            if replace:
                staged = tmp_path / "new.dat"
                staged.write_bytes(b"other")
                staged.replace(output)
        return evidence

    monkeypatch.setattr(project, "fingerprint", during_hash)
    with ThreadPoolExecutor(max_workers=1) as pool:
        if replace:
            with pytest.raises(ValueError, match="Treatment output changed"):
                project.record_project_treatment(provenance, {"save_path": output}, {})
        else:
            project.record_project_treatment(provenance, {"save_path": output}, {})
    sample = project.load_manifest(manifest)["samples"]["signal"]
    assert len(sample["paired_runs"]) == 1
    if replace:
        assert "treatments" not in sample
    else:
        assert sample["treatments"][0]["dat"] == {"path": "test.dat", **fingerprint(output)}
