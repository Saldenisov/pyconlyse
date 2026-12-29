"""Paired H5 close, project registration and export with synthetic frames only."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import h5py
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web/backend")]

from recording_metadata_recovery import reconcile_metadata
from vd2_paired_acquisition import PairedAcquisition
from vd2_paired_analysis import PairedAnalysis
from vd2_paired_storage import DarkReference, PairedRecording
from vd2_project_manifest import MANIFEST_NAME, SCHEMA, fingerprint, load_manifest, record_paired_project_run


@pytest.fixture
def capture(tmp_path):
    folder = tmp_path / "signal"
    folder.mkdir()
    path = folder / "signal.h5"
    dark_path = folder / "bruit.h5"
    with h5py.File(dark_path, "x") as h5:
        h5["raw_data"] = np.zeros((2, 4, 5), dtype=np.uint16)
    dark = {"id": "dark", "sample": "signal", "phase": "BRUIT", "status": "completed",
            "h5": {"path": "signal/bruit.h5", **fingerprint(dark_path)}}
    manifest = tmp_path / MANIFEST_NAME
    manifest.write_text(json.dumps({
        "schema": SCHEMA, "version": 1, "project_id": "test", "artifacts": {"dark": dark},
        "samples": {"signal": {"name": "signal", "folder": "signal", "phases": {"BRUIT": "dark"}}},
    }), encoding="utf-8")
    reference = DarkReference("dark", dark, np.zeros((4, 5)), (), np.arange(4.), np.arange(5.), "us", "")
    config = dict(sample_name="signal", mode="fixed", guided=True, pair_limit=1,
                  first_map_with_electrons=True, photodiode_mode="off", method="mean_pair_od")
    machine = {"readout_backend": "tango"}
    recording = PairedRecording(path, reference, config, machine)
    try:
        frames = [np.full((4, 5), count, dtype=np.uint16) for count in (90, 110)]
        for i, frame in enumerate(frames):
            recording.append(frame, i, 100. * i, 1 - i)
        analysis = PairedAnalysis(reference.image, None)
        analysis.add(*frames)
        recording.commit_pair()
        run = PairedAcquisition(auto_treatment=lambda *a, **kw: pytest.fail("Unexpected DAT export"))
        run._update(**config, active=True, status="acquiring", job_id="test", h5_path=str(path),
                    frames_recorded=2, pairs_recorded=1, bruit_artifact_id="dark")
        run._preview, run._preview_bruit = {"pixels_b64": "preview"}, reference.image

        def finish(errors=None):
            run._finish(tmp_path, SimpleNamespace(sample_name="signal"), recording, analysis, None,
                        errors or [], "pair_count_reached", False, machine)
            assert run._preview is None and run._preview_bruit is None
            result = run.status()
            assert not result["active"] and not result["stage"] and result["h5_path"] == str(path)
            return result

        yield run, recording, path, manifest, finish
    finally:
        if recording.file:
            recording.file.close()


@pytest.mark.parametrize("damage", [{"phase": []}, {"phase": "UNKNOWN"}, {"sample": {}}, {"status": []}, None])
def test_missing_or_corrupt_history_can_be_repaired_from_closed_h5(capture, damage):
    _, _, path, manifest, finish = capture
    valid = manifest.read_bytes()
    if damage is None:
        manifest.unlink()
    else:
        data = json.loads(valid)
        data["artifacts"]["dark"].update(damage)
        manifest.write_text(json.dumps(data), encoding="utf-8")
        corrupt = manifest.read_bytes()
        with pytest.raises(ValueError, match="Invalid manifest acquisition identity"):
            load_manifest(manifest)

    result = finish()
    assert result["status"] == "completed" and not result["error"]
    assert result["manifest_warning"] and "manifest_path" not in result
    assert result["treatment_status"] == "skipped"
    assert result["metadata_path"] == str(path.with_suffix(".json"))
    assert not manifest.exists() if damage is None else manifest.read_bytes() == corrupt
    original = path.read_bytes()
    manifest.write_bytes(valid)
    # Reconstruct the retry using only the verified files, including after a worker restart.
    report = reconcile_metadata(path, check_project=True)
    assert report["state"] == "current" and report["project_review"]["state"] == "missing"
    candidate = report["project_review"]["candidate"]
    evidence = dict(candidate, metadata_path=report["sidecar"])
    for _ in range(2):
        record_paired_project_run(manifest.parent, "signal", path, evidence)
    assert load_manifest(manifest)["samples"]["signal"]["paired_runs"] == [candidate]
    assert reconcile_metadata(path, check_project=True)["project_review"]["state"] == "current"
    assert path.read_bytes() == original


def test_h5_close_failure_suppresses_history_and_exports(capture, monkeypatch):
    _, recording, path, manifest, finish = capture
    original = manifest.read_bytes()
    close = recording.file.close

    def failed_close():
        close()
        raise OSError("close failed")

    monkeypatch.setattr(recording.file, "close", failed_close)
    result = finish()
    assert (result["status"], result["stop_reason"]) == ("failed", "fault")
    assert "H5 finalization failed: close failed" in result["error"]
    assert manifest.read_bytes() == original and not path.with_suffix(".json").exists()
    assert "manifest_path" not in result and "metadata_path" not in result


@pytest.mark.parametrize("errors", [[], ["frame gap"]])
def test_unexpected_history_error_keeps_capture_outcome(capture, errors):
    run, _, path, _, finish = capture

    def broken_writer(*_):
        raise RuntimeError("writer offline")

    run._project_writer = broken_writer
    result = finish(errors)
    with h5py.File(path) as h5:
        assert h5["metadata"].attrs["status"] == result["status"] == ("failed" if errors else "completed")
    assert result["error"] == " | ".join(errors)
    assert "writer offline" in result["manifest_warning"]


def test_json_and_dat_faults_do_not_change_capture_or_history(capture, monkeypatch):
    run, _, path, manifest, finish = capture

    def broken_json(*_):
        raise TypeError("invalid metadata")

    def broken_export(*_, paired_run_id):
        assert paired_run_id == "test" and not run.status()["active"]
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr("vd2_paired_export.write_paired_metadata", broken_json)
    run._auto_treatment = broken_export
    result = finish()
    assert result["status"] == "completed" and not result["error"]
    assert "invalid metadata" in result["export_warning"] and not path.with_suffix(".json").exists()
    assert result["treatment_status"] == "failed" and "queue unavailable" in result["treatment_warning"]
    assert result["manifest_path"] == str(manifest)
    assert reconcile_metadata(path, check_project=True)["project_review"]["state"] == "current"
