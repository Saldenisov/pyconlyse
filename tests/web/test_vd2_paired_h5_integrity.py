"""Partial-write fixtures for native VD2 recordings, with no equipment I/O."""

import json
from pathlib import Path
import subprocess
import sys

import h5py
import numpy as np
import pytest

from utilities.dataio.vd2_spectral_od import SPECTRAL_MODES, read_paired_od
from utilities.dataio.vd2_paired_integrity import inspect_paired_prefix, require_finalized_pairs

BACKEND = Path(__file__).resolve().parents[2] / "web/backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from vd2_paired_analysis import PairedAnalysis
from vd2_paired_storage import DarkReference, PairedRecording


def write_capture(path, *, marker, roles, sequence=None, timestamps=None, raw_count=4):
    base = np.full((6, 8), 110, dtype=np.uint16)
    absorption = base.copy()
    absorption[:, 4:] = 90
    extreme_abs = base.copy()
    extreme_abs[:, 4:] = 16
    extreme_base = base.copy()
    extreme_base[:, 4:] = 800
    with h5py.File(path, "w") as file:
        file["wavelengths"] = np.arange(600, 606)
        file["timedelays"] = np.arange(8)
        file["background"] = np.full_like(base, 10)
        file["raw_data"] = [base, absorption, extreme_base, extreme_abs][:raw_count]
        file["beam_on"] = roles
        file["camera_sequence"] = np.arange(10, 10 + raw_count) if sequence is None else sequence
        file["camera_timestamp_ms"] = np.arange(raw_count) * 100.0 if timestamps is None else timestamps
        file.create_group("metadata").attrs.update(
            phase="PAIRED", status="recording", frame_count=marker,
            configuration='{"first_map_with_electrons": false, "band": {"monitor_rows": 4}}',
        )


@pytest.mark.parametrize("mode", ["averaged", "individual", *SPECTRAL_MODES])
@pytest.mark.parametrize("tail", [
    {"marker": 2, "roles": [0, 1, 0, 1]},
    {"marker": 4, "roles": [0, 1, 0]},
    {"marker": 4, "roles": [0, 1, 0, 0]},
    {"marker": 4, "roles": [0, 1, 0, 1], "sequence": [10, 11, 12, 14]},
    {"marker": 4, "roles": [0, 1, 0, 1], "timestamps": [0., 100., 200., 400.]},
    {"marker": 3, "roles": [0, 1, 0], "raw_count": 3},
])
def test_paired_od_uses_only_complete_pairs_from_verified_prefix(tmp_path, mode, tail):
    path = tmp_path / "capture.h5"
    write_capture(path, **tail)

    values, _ = read_paired_od(path, mode)

    np.testing.assert_allclose(values[:, :4], 0, atol=1e-12)
    np.testing.assert_allclose(values[:, 4:], np.log10(100 / 80), atol=1e-12)


def test_one_committed_frame_cannot_form_a_pair(tmp_path):
    path = tmp_path / "capture.h5"
    write_capture(path, marker=1, roles=[0, 1, 0, 1])

    with pytest.raises(ValueError, match="No complete.*pairs"):
        read_paired_od(path, "averaged")


def open_recording(path):
    dark = DarkReference("dark", {"h5": {"path": "BRUIT.h5"}}, np.full((6, 8), 10.), (),
                         np.arange(600, 606), np.arange(8), "ns", "")
    recording = PairedRecording(path, dark, {"first_map_with_electrons": False}, {})
    base = np.full((6, 8), 110, dtype=np.uint16)
    absorption = base.copy()
    absorption[:, 4:] = 90
    recording.append(base, 0, 0., 0)
    recording.append(absorption, 1, 100., 1)
    analysis = PairedAnalysis(dark.image, None)
    analysis.add(absorption, base)
    return recording, analysis, base, absorption


@pytest.mark.parametrize("dataset", ["raw_data", "beam_on", "camera_sequence", "camera_timestamp_ms"])
@pytest.mark.parametrize("operation", ["resize", "__setitem__"])
def test_dataset_write_failure_retains_the_tail_and_previous_pair(tmp_path, monkeypatch, dataset, operation):
    path = tmp_path / "capture.h5"
    recording, analysis, base, absorption = open_recording(path)
    recording.append(base, 2, 200., 0)
    original = getattr(h5py.Dataset, operation)

    def fail_after_write(target, *args, **kwargs):
        original(target, *args, **kwargs)
        if target.name == f"/{dataset}":
            raise OSError("simulated H5 dataset write fault")

    with monkeypatch.context() as inject:
        inject.setattr(h5py.Dataset, operation, fail_after_write)
        with pytest.raises(OSError, match="dataset write fault"):
            recording.append(absorption, 3, 300., 1)
    with pytest.raises(RuntimeError, match="after a failed"):
        recording.append(absorption, 3, 300., 1)
    summary = {"status": "completed", "pairs_recorded": 1}
    recording.finish(analysis, summary)
    assert (summary["status"], summary["frames_recorded"], summary["pairs_recorded"]) == ("failed", 3, 1)
    with h5py.File(path, "r") as handle:
        assert len(handle["raw_data"]) == 4
        assert inspect_paired_prefix(handle).pairs == 1
        assert handle["metadata"].attrs["status"] == "failed"
        assert json.loads(handle["metadata"].attrs["summary"])["pairs_recorded"] == 1
    values, _ = read_paired_od(path, "averaged")
    np.testing.assert_allclose(values[:, 4:], np.log10(100 / 80), atol=1e-12)


@pytest.mark.parametrize("stage", ["data_flush", "marker_write", "marker_flush", "analysis_write",
                                   "summary_flush", "status_flush"])
def test_flush_or_metadata_failure_preserves_raw_pairs(tmp_path, monkeypatch, stage):
    path = tmp_path / "capture.h5"
    recording, analysis, base, absorption = open_recording(path)
    flush = h5py.File.flush
    modify = h5py.AttributeManager.modify
    create = h5py.File.create_dataset
    flushes = 0

    def fail_after_flush(target):
        nonlocal flushes
        flush(target)
        flushes += 1
        if flushes == {"data_flush": 1, "marker_flush": 2, "summary_flush": 1, "status_flush": 2}.get(stage):
            raise OSError("simulated H5 flush fault")

    def fail_after_commit_marker(target, key, value):
        modify(target, key, value)
        if (key, value) == ("frame_count", 3):
            raise OSError("simulated H5 commit marker fault")

    def fail_after_derived_write(target, name, *args, **kwargs):
        dataset = create(target, name, *args, **kwargs)
        if name == "valid_pair_count":
            raise OSError("simulated H5 analysis write fault")
        return dataset

    summary = {"status": "completed", "pairs_recorded": 1}
    with monkeypatch.context() as inject:
        inject.setattr(h5py.File, "flush", fail_after_flush)
        if stage == "marker_write":
            inject.setattr(h5py.AttributeManager, "modify", fail_after_commit_marker)
        if stage in ("data_flush", "marker_write", "marker_flush"):
            with pytest.raises(OSError, match="simulated H5"):
                recording.append(base, 2, 200., 0)
        else:
            if stage == "analysis_write":
                inject.setattr(h5py.File, "create_dataset", fail_after_derived_write)
            with pytest.raises(OSError, match="simulated H5"):
                recording.finish(analysis, summary)
    if recording.file.id.valid:
        recording.finish(analysis, summary)
    assert (summary["status"], summary["frames_recorded"], summary["pairs_recorded"]) == ("failed", 2, 1)
    with h5py.File(path, "r") as handle:
        assert handle["metadata"].attrs["frame_count"] == 2
        assert handle["metadata"].attrs["status"] == "failed"
        assert inspect_paired_prefix(handle).pairs == 1
        with pytest.raises(ValueError, match="failed|incomplete"):
            require_finalized_pairs(handle)


def test_child_exit_before_commit_keeps_a_readable_verified_prefix(tmp_path):
    path = tmp_path / "capture.h5"
    child = """
import os
import sys
from pathlib import Path
from tests.web.test_vd2_paired_h5_integrity import open_recording

recording, _, base, absorption = open_recording(Path(sys.argv[1]))
recording.append(base, 2, 200., 0)
for dataset, value in ((recording.raw, absorption), (recording.sequence, 3),
                       (recording.times, 300.), (recording.roles, 1)):
    dataset.resize(4, axis=0)
    dataset[3] = value
recording.file.flush()
os._exit(17)
"""
    process = subprocess.run([sys.executable, "-c", child, str(path)], cwd=BACKEND.parents[1],
                             capture_output=True, text=True, timeout=30)
    assert process.returncode == 17, process.stderr
    with h5py.File(path, "r") as handle:
        assert len(handle["raw_data"]) == 4
        assert handle["metadata"].attrs["frame_count"] == 3
        assert inspect_paired_prefix(handle).pairs == 1
        assert handle["metadata"].attrs["status"] == "recording"
    values, _ = read_paired_od(path, "averaged")
    np.testing.assert_allclose(values[:, 4:], np.log10(100 / 80), atol=1e-12)


def test_unreadable_file_raises_io_error(tmp_path):
    path = tmp_path / "capture.h5"
    path.write_bytes(b"not an HDF5 file")
    with pytest.raises(OSError):
        read_paired_od(path, "averaged")


def test_completed_recording_uses_the_declared_pair_count(tmp_path):
    path = tmp_path / "capture.h5"
    write_capture(path, marker=4, roles=[0, 1, 0, 1])
    with h5py.File(path, "r+") as handle:
        handle["metadata"].attrs.update(status="completed", pair_count=1)
        with pytest.raises(ValueError, match="declares 1 pairs"):
            require_finalized_pairs(handle)
    values, _ = read_paired_od(path, "averaged")
    np.testing.assert_allclose(values[:, 4:], np.log10(100 / 80), atol=1e-12)


def test_native_completion_requires_a_pair_count_marker(tmp_path):
    path = tmp_path / "capture.h5"
    write_capture(path, marker=4, roles=[0, 1, 0, 1])
    with h5py.File(path, "r+") as handle:
        handle["metadata"].attrs["status"] = "completed"
    with pytest.raises(ValueError, match="No complete.*pairs"):
        read_paired_od(path, "averaged")


@pytest.mark.parametrize("name,replacement,error", [
    ("camera_sequence", None, "camera_sequence"),
    ("beam_on", [0., 1., 0., 1.], "beam_on"),
    ("raw_data", np.zeros((4, 3, 5)), "raw frame geometry"),
])
def test_readable_file_with_invalid_frame_schema_fails_closed(tmp_path, name, replacement, error):
    path = tmp_path / "capture.h5"
    write_capture(path, marker=4, roles=[0, 1, 0, 1])
    with h5py.File(path, "r+") as handle:
        del handle[name]
        if replacement is not None:
            handle[name] = replacement
    with pytest.raises(ValueError, match=error):
        read_paired_od(path, "averaged")


def test_sam_excludes_the_tail_and_preserves_its_marker_in_the_copy(tmp_path):
    from treatment_service import TreatmentDataService

    path = tmp_path / "capture.h5"
    write_capture(path, marker=2, roles=[0, 1, 0, 1])
    before = path.read_bytes()
    service = TreatmentDataService()
    with pytest.raises(ValueError, match="to a separate file"):
        service.save_file_sam_cleaned_h5(path, 90., 100., path.name)
    summary = service.save_file_sam_cleaned_h5(path, 90., 100.)
    assert summary["kept_indices"] == [0, 1]
    assert summary["removed_records"] == [{"index": 2, "reason": "incomplete_pair"},
                                         {"index": 3, "reason": "incomplete_pair"}]
    copy = Path(summary["output_path"])
    with h5py.File(copy, "r") as handle:
        assert handle["metadata"].attrs["frame_count"] == 2
        assert handle["metadata"].attrs["status"] == "recording"
        assert len(handle["raw_data"]) == 4
        assert handle["map_selection/included"][:].tolist() == [True, True, False, False]
    np.testing.assert_allclose(read_paired_od(copy, "averaged")[0][:, 4:], np.log10(100 / 80), atol=1e-12)
    assert path.read_bytes() == before


def test_web_individual_calculation_with_external_bruit_uses_only_complete_pairs(tmp_path):
    from treatment_service import TreatmentDataService

    path = tmp_path / "capture.h5"
    write_capture(path, marker=3, roles=[0, 1, 0, 1])
    bruit = tmp_path / "bruit.h5"
    with h5py.File(path, "r+") as handle, h5py.File(bruit, "w") as noise:
        for axis in ("wavelengths", "timedelays"):
            noise[axis] = handle[axis][:]
        noise["raw_data"] = [handle["background"][:]]
        del handle["background"]
    values, _, _ = TreatmentDataService()._calc_his_noise("offline", {
        "paths": {"ABS+BASE": str(path), "NOISE": str(bruit)}, "calc_mode": "individual",
    })
    np.testing.assert_allclose(values[:, 4:], np.log10(100 / 80), atol=1e-12)
