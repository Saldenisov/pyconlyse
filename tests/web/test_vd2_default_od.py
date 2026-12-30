"""Default DAT publication must reuse pixels without coupling the output files."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
from utilities.dataio.vd2_default_od import standard_exports
from utilities.dataio.vd2_spectral_od import (
    SPECTRAL_SUM,
    default_reference,
    paired_reference,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import vd2_auto_treatment as auto
from treatment_service import TreatmentDataService


def inputs(root, paired, dtype=np.uint16):
    rng = np.random.default_rng(411)
    raw = rng.uniform(10, 450, (10, 12, 40)).astype(dtype)
    raw[0] = 0  # Rejected for matching, still included in the ordinary average.
    raw[7] = 0
    paths = {}
    for role in ["ABS+BASE"] if paired else ["ABS", "BASE", "NOISE"]:
        path = root / (role + ".h5")
        paths[role] = str(path)
        with h5py.File(path, "w") as h:
            h["wavelengths"] = 510.0 + np.arange(12)
            h["timedelays"] = np.arange(40, dtype=float)
            meta = h.create_group("metadata")
            meta.attrs["time_scale"] = "us"
            if paired:
                h["background"] = np.full((12, 40), 2.0)
                h["beam_on"] = [0, 1] * 5
                meta.attrs["spectral_reference"] = json.dumps(
                    {"start": 2, "stop": 17, "column_start": 3, "column_stop": 10}
                )
                h["raw_data"] = raw
            elif role == "NOISE":
                h["raw_data"] = rng.uniform(1, 6, (5, 40, 12)).astype(dtype)
            else:
                h["raw_data"] = raw[(1 if role == "ABS" else 0) :: 2].transpose(0, 2, 1)
            h["map_selection/included"] = np.arange(len(h["raw_data"])) != 2
    return paths


@pytest.mark.parametrize("paired", [True, False])
@pytest.mark.parametrize("dtype", [np.uint16, np.float32, np.float64])
def test_export_matches_independent_modes(tmp_path, paired, dtype):
    paths = inputs(tmp_path, paired, dtype)
    grouped = standard_exports(paths, paired)
    service = TreatmentDataService()
    source = paths["ABS+BASE" if paired else "ABS"]
    with h5py.File(source, "r") as h:
        ref = paired_reference(h) if paired else default_reference(h)
    for mode, (actual, info, reference) in grouped.items():
        assert reference == (ref if mode == SPECTRAL_SUM else None)
        state = dict(
            paths=paths, calc_mode=mode, spectral_reference=dict(ref, source=source)
        )
        if paired:
            expected, axes, _ = service._calc_his_noise("test", state)
        else:
            expected, axes, _ = service._calc_abs_base_noise(state)
        np.testing.assert_array_equal(info.wavelengths, axes.wavelengths)
        np.testing.assert_array_equal(info.timedelays, axes.timedelays)
        assert actual.tobytes() == expected.tobytes()


def publish(root, paths, monkeypatch, existing=None):
    outcome = {}
    project = dict(project_folder=root, manifest_path="unused", project_id="project")
    sample = dict(
        name="test",
        inputs=paths,
        artifact_ids={},
        paired="ABS+BASE" in paths,
        result_paths=existing or {},
    )
    monkeypatch.setattr(auto, "record_project_treatment", lambda *_: None)
    auto._process_default_results(project, sample, outcome.update)
    return outcome


@pytest.mark.parametrize("paired", [True, False])
def test_default_publication_reads_every_selected_frame_once(
    tmp_path, paired, monkeypatch
):
    paths = inputs(tmp_path, paired)
    read = h5py.Dataset.__getitem__
    frames = []

    def track(dataset, index):
        if dataset.name == "/raw_data":
            frames.append((Path(dataset.file.filename).stem, int(index)))
        return read(dataset, index)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", track)
    result = publish(tmp_path, paths, monkeypatch)
    assert result["treatment_status"] == "completed", result
    assert sorted(frames) == sorted(
        (role, i) for role in paths for i in range(10 if paired else 5) if i != 2
    )


def test_damaged_reference_still_exports_average(tmp_path, monkeypatch):
    paths = inputs(tmp_path, True)
    with h5py.File(paths["ABS+BASE"], "r+") as h:
        h["metadata"].attrs["spectral_reference"] = '{"start":0,"stop":999}'
    outcome = publish(tmp_path, paths, monkeypatch)
    assert outcome["treatment_status"] == "partial"
    assert list(outcome["dat_paths"]) == ["averaged"]
    assert "Invalid spectral-reference time rows" in outcome["treatment_warning"]


@pytest.mark.parametrize("mode", ["averaged", SPECTRAL_SUM])
def test_resume_does_not_rebuild_existing_mode(tmp_path, monkeypatch, mode):
    paths = inputs(tmp_path, True)

    def unused(*args, **kwargs):
        pytest.fail("file-only result created a UI preview or a full DAT snapshot")

    monkeypatch.setattr(TreatmentDataService, "_store_od_result", unused)
    monkeypatch.setattr(TreatmentDataService, "_build_ascii_export", unused)
    monkeypatch.setattr(
        auto, "standard_exports", lambda *_: pytest.fail("unwanted full export")
    )
    saved = tmp_path / "existing.dat"
    saved.write_bytes(b"unchanged")
    result = publish(tmp_path, paths, monkeypatch, {mode: str(saved)})
    assert result["treatment_status"] == "completed", result
    assert result["dat_paths"][mode] == str(saved)
    assert saved.read_bytes() == b"unchanged"


def test_auto_publication_retries_name_without_touching_competing_files(
    tmp_path, monkeypatch
):
    paths = inputs(tmp_path, True)
    attempts = []
    real_publish = auto.publish_new

    def race(staged, destination):
        if not attempts:
            destination.write_bytes(b"other writer")
            destination.with_name(destination.stem + "_2.dat").write_bytes(b"previous")
        attempts.append((staged, destination))
        real_publish(staged, destination)

    monkeypatch.setattr(auto, "publish_new", race)
    outcome = publish(tmp_path, paths, monkeypatch)
    assert outcome["treatment_status"] == "completed", outcome
    staged, first = attempts[0]
    assert first.read_bytes() == b"other writer"
    assert attempts[1][1].read_bytes() == b"previous"
    assert attempts[1][0] == attempts[2][0] == staged
    final = first.with_name(first.stem + "_3.dat")
    assert Path(outcome["dat_paths"]["averaged"]) == final
    assert np.loadtxt(final).shape == (13, 41)
    assert not any(path.exists() for path, _ in attempts)


@pytest.mark.parametrize("diode,fmt", [(False, "%.4f"), (True, "%.12g")])
def test_file_only_publication_matches_interactive_dat(tmp_path, diode, fmt):
    service = TreatmentDataService()
    info = SimpleNamespace(
        wavelengths=np.array([401.12345, 445.67891]),
        timedelays=np.array([[0.00456], [0.998765]]),
        photodiode=diode,
    )
    data = np.array([[0.123456, np.nan], [-0.0, -0.003456789012345]])
    expected = tmp_path / "interactive.dat"
    np.savetxt(
        expected, service._build_ascii_export(data, info), delimiter="\t", fmt=fmt
    )
    state = {"save_folder": str(tmp_path), "save_file_name": "auto.dat"}
    saved = service.save_computed_od(data, info, state)
    assert Path(saved["save_path"]).read_bytes() == expected.read_bytes()
    assert saved["bytes"] == expected.stat().st_size
    assert (saved["rows"], saved["cols"]) == (3, 3)
