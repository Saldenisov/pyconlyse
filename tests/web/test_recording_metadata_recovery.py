"""Exercise terminal flush, rename and sidecar failure without any devices."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile

import h5py
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web/backend"), str(Path(__file__).parent)]

from pump_probe_v0_storage import V0TangoRunWriter
from recording_metadata_recovery import reconcile_metadata
from test_trancon_tango_storage import config, frames, plan, record
from vd2_paired_analysis import PairedAnalysis
from vd2_paired_export import paired_metadata
from vd2_paired_storage import DarkReference, PairedRecording
from vd2_project_manifest import fingerprint
from vd2_waveforms import store_waveforms


def _v0(root, boundary=None, shots=6, *, intent=None, settings=None):
    intent = intent or plan()
    cfg = config()
    if settings is not None:
        cfg["settings"] = settings
    writer = V0TangoRunWriter([500., 600.], intent.delays, intent.positions, 2, cfg,
                              run_id="run", plan=intent, h5_directory=root)
    for i in range(shots):
        record(writer, frames(i + 1), str(i).encode(), point=i // 2)
    if boundary == "flush":
        flush = h5py.File.flush

        def interrupted_flush(handle):
            flush(handle)
            if "metadata/run_status" in handle:
                os._exit(73)

        h5py.File.flush = interrupted_flush
    if boundary == "rename":
        writer._write_dat = lambda od: os._exit(73)
    writer.finalize("completed" if shots == 6 else "stopped")
    return writer.h5_path


def _vd2(root, *, precision=False, guided=True, tail=False, folder_name="water", voice=None):
    folder = root / folder_name
    folder.mkdir()
    path = folder / ("signal.h5" if guided else "Absorption_Base-test.h5")
    dark_path = folder / "bruit.h5"
    shape = (4, 5)
    with h5py.File(dark_path, "x") as handle:
        handle["raw_data"] = np.full((2, *shape), 10, dtype=np.uint16)
    dark = DarkReference("dark-1", {"h5": {"path": f"{folder_name}/bruit.h5", **fingerprint(dark_path)}},
                         np.full(shape, 10.), (), np.arange(4.) + 500., np.arange(5.), "us", "")
    settings = {"sample_name": "signal", "mode": "fixed", "sample_description": "test",
                "guided": guided, "pair_limit": 1,
                "first_map_with_electrons": True, "photodiode_mode": "off", "method": "mean_pair_od"}
    if tail:
        settings.update(pair_limit=2, photodiode_mode="record")
    if precision:
        settings.update(mode="precision", target_mod=5.)
    machine = {"readout_backend": "tango", "streak_control": {"values": {"gain": 12}}}
    run = PairedRecording(path, dark, dict(settings, sample_voice=voice), machine)
    reference = {"start": 0, "stop": 3}
    run.metadata.attrs["spectral_reference"] = json.dumps(reference)
    images = [np.full(shape, value, dtype=np.uint16) for value in (90, 110)]
    if tail:
        scope = run.file.create_group("oscilloscope")
        trace = SimpleNamespace(adc=np.arange(12, dtype=np.int8), dt=1e-9, t0=0.,
                                gain=.01, offset=0., ceiling=119.)
    for i, image in enumerate(images):
        run.append(image, 100 + i, 1000. + i * 100., 1 - i)
        if tail:
            t = 1. + i * .1
            store_waveforms(scope, 100 + i, (t, t - .01, t + .01, trace, trace))
    analysis = PairedAnalysis(dark.image, None)
    analysis.add(*images)
    run.commit_pair()
    summary = dict(**settings, job_id="test", active=False, status="completed",
                   stop_reason="pair_limit" if precision else "pair_count_reached",
                   frames_recorded=2, pairs_recorded=1, bruit_artifact_id="dark-1", h5_path=str(path),
                   spectral_reference=reference, completed_at="2026-12-22T13:45:00+00:00")
    if tail:
        run.append(images[0], 102, 1200., 1)
        store_waveforms(scope, 102, (1.2, 1.19, 1.21, trace, trace))
        summary.update(status="stopped", stop_reason="operator_stop", frames_recorded=3)
    if precision:
        summary["target_mod"] = 3.
    run.finish(analysis, summary)
    return path


def _interrupt(root, boundary):
    process = subprocess.run([sys.executable, "-B", __file__, str(root), boundary],
                             capture_output=True, timeout=40)
    assert process.returncode == 73, process.stderr


if __name__ == "__main__":
    root = Path(sys.argv[1])
    tempfile.tempdir = str(root)
    if sys.argv[2] == "vd2":
        _vd2(root)
        os._exit(73)
    _v0(root, sys.argv[2])


@pytest.mark.parametrize("boundary", ["flush", "rename"])
def test_crash_leaves_stale_settings_and_repair_never_overwrites(tmp_path, boundary):
    _interrupt(tmp_path, boundary)
    path = tmp_path / ("run.h5.partial" if boundary == "flush" else "run.h5")
    settings = tmp_path / "run.settings.json"
    old = (path.read_bytes(), settings.read_bytes())
    report = reconcile_metadata(path)
    output = Path(report["sidecar"])
    assert report["state"] == "stale" and not output.exists()
    assert output.name == "run.recovered.settings.json"
    assert reconcile_metadata(path, publish=True)["state"] == "created"
    result = json.loads(output.read_text())["run"]
    assert result["status"] == "completed" and result["frame_counts"] == [2, 2, 2]
    assert result["h5"] == path.name and result["checkpoint"] is None
    assert reconcile_metadata(path, publish=True)["state"] == "current"
    assert (path.read_bytes(), settings.read_bytes()) == old
    output.write_text("null")
    with pytest.raises(ValueError):
        reconcile_metadata(path, publish=True)
    assert output.read_text() == "null"


def test_vd2_crash_after_close_cli_publishes_only_missing_json(tmp_path):
    _interrupt(tmp_path, "vd2")
    path = tmp_path / "water/signal.h5"
    sidecar = path.with_suffix(".json")
    old = path.read_bytes()
    with h5py.File(path) as h5:
        attrs = h5["metadata"].attrs
        expected = paired_metadata(path, json.loads(attrs["summary"]), json.loads(attrs["machine_before"]))
    for args, state in (([], "missing"), (["--publish"], "created"), (["--publish"], "current")):
        result = subprocess.run([sys.executable, "-B", ROOT / "scripts/recover_recording_metadata.py", path, *args],
                                capture_output=True, timeout=40, check=True)
        assert json.loads(result.stdout)["state"] == state
        assert sidecar.exists() == bool(args)
    assert json.loads(sidecar.read_text()) == expected
    assert path.read_bytes() == old
    assert sorted(p.name for p in path.parent.iterdir()) == ["bruit.h5", "signal.h5", "signal.json"]


@pytest.mark.parametrize("shots", [0, 3, 6])
def test_v0_round_trip_and_legacy_timestamp(tmp_path, monkeypatch, shots):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    path = _v0(tmp_path, shots=shots)
    sidecar = tmp_path / "run.settings.json"
    expected = json.loads(sidecar.read_text())
    assert reconcile_metadata(path)["state"] == "current"
    sidecar.unlink()
    assert reconcile_metadata(path, publish=True)["state"] == "created"
    assert json.loads(sidecar.read_text()) == expected
    from datetime import datetime, timedelta

    finished = datetime.fromisoformat(expected["run"]["finished_utc"])
    expected["run"]["finished_utc"] = (finished + timedelta(milliseconds=30)).isoformat()
    sidecar.write_text(json.dumps(expected))
    assert reconcile_metadata(path)["state"] == "current"
    expected["run"]["finished_utc"] = "bad date"
    sidecar.write_text(json.dumps(expected))
    with pytest.raises(ValueError):
        reconcile_metadata(path, publish=True)


@pytest.mark.parametrize("damage", ["od", "mean_spectra", "raw_data", "plan", "null", "different", "bool"])
def test_v0_refuses_conflicts_and_damaged_datasets(tmp_path, monkeypatch, damage):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    path = _v0(tmp_path)
    target = tmp_path / "run.settings.json"
    doc = json.loads(target.read_text())
    if damage == "null":
        doc["run"] = None
    elif damage == "different":
        doc["run"]["id"] = "other"
    elif damage == "bool":
        doc["version"] = True
    else:
        with h5py.File(path, "r+") as h5:
            if damage == "plan":
                cfg = json.loads(h5["metadata/config_json"][()])
                cfg["settings"] = {"delay_points_ps": [1., 2., 3.]}
                h5["metadata/config_json"][()] = json.dumps(cfg)
            else:
                h5[damage][(0,) * h5[damage].ndim] += 1
        target.unlink()
    if target.exists():
        target.write_text(json.dumps(doc))
    original = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    with pytest.raises(ValueError):
        reconcile_metadata(path, publish=True)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == original


@pytest.mark.parametrize("damage", ["paired_od", "raw_data", "phase", "method", "spectral_reference", "target_mod",
                                    "job_id", "stop_reason", "pairs_recorded", "wrong_backend", "bruit"])
def test_vd2_refuses_inconsistent_evidence(tmp_path, damage):
    path = _vd2(tmp_path)
    with h5py.File(path, "r+") as h5:
        meta = h5["metadata"].attrs
        if damage in {"paired_od", "raw_data"}:
            h5[damage][(0,) * h5[damage].ndim] += 1
        elif damage == "phase":
            h5["beam_on"][1] = 1
        elif damage == "wrong_backend":
            meta["camera_sequence_source"] = "his_frame_index"
        elif damage == "bruit":
            path.with_name("bruit.h5").unlink()
        else:
            summary = json.loads(meta["summary"])
            summary[damage] = {"spectral_reference": {"start": 1, "stop": 2}, "pairs_recorded": True,
                               "job_id": []}.get(damage, "other")
            meta["summary"] = json.dumps(summary)
    with pytest.raises((OSError, ValueError)):
        reconcile_metadata(path, publish=True)
    assert not path.with_suffix(".json").exists()


def test_vd2_precision_can_change_target_during_the_run(tmp_path):
    path = _vd2(tmp_path, precision=True)
    reconcile_metadata(path, publish=True)
    assert json.loads(path.with_suffix(".json").read_text())["target_mod"] == 3.


def test_vd2_unguided_name_requires_the_same_job(tmp_path):
    path = _vd2(tmp_path, guided=False)
    assert reconcile_metadata(path)["state"] == "missing"
    with h5py.File(path, "r+") as h5:
        attrs = h5["metadata"].attrs
        attrs["summary"] = json.dumps({**json.loads(attrs["summary"]), "job_id": "unrelated"})
    with pytest.raises(ValueError, match="filename"):
        reconcile_metadata(path, publish=True)
    assert not path.with_suffix(".json").exists()


def test_v0_null_delay_list_must_recreate_the_original_grid(tmp_path, monkeypatch):
    from pump_probe_v0_scanplan import build_scan_plan

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    settings = {"delay_points_ps": None, "scan_start_ps": 0., "delay_step_ps": 2.,
                "point_count": 3, "pulses_per_point": 2, "real_zero_ps": 0.}
    intent = build_scan_plan(settings, .5, -100., 2.)
    path = _v0(tmp_path, intent=intent, settings=settings)
    assert reconcile_metadata(path)["state"] == "current"
    (tmp_path / "run.settings.json").unlink()
    with h5py.File(path, "r+") as h5:
        cfg = json.loads(h5["metadata/config_json"][()])
        cfg["settings"]["scan_start_ps"] = 100.
        h5["metadata/config_json"][()] = json.dumps(cfg)
    with pytest.raises(ValueError, match="scan plan"):
        reconcile_metadata(path, publish=True)
    assert not (tmp_path / "run.settings.json").exists()


@pytest.mark.parametrize("damage", [None, "trace", "frame", "completed"])
def test_stop_between_flashes_verifies_the_tail_but_keeps_od_paired(tmp_path, damage):
    from utilities.dataio.vd2_photodiode import validate_waveform_timing

    path = _vd2(tmp_path, tail=True)
    with h5py.File(path, "r+") as h5:
        with pytest.raises(ValueError):
            validate_waveform_timing(h5)  # Normal treatment still requires even pairs.
        if damage == "trace":
            h5["oscilloscope/camera_sequence"][2] += 1
        elif damage == "frame":
            h5["raw_data"][2, 0, 0] += 1
        elif damage == "completed":
            attrs = h5["metadata"].attrs
            attrs["status"] = "completed"
            attrs["summary"] = json.dumps({**json.loads(attrs["summary"]), "status": "completed"})
    sidecar = path.with_suffix(".json")
    if damage:
        with pytest.raises(ValueError):
            reconcile_metadata(path, publish=True)
        assert not sidecar.exists()
    else:
        reconcile_metadata(path, publish=True)
        result = json.loads(sidecar.read_text())
        assert (result["frames_recorded"], result["pairs_recorded"]) == (3, 1)
