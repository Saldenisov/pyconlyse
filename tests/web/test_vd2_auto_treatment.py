"""Automatic OD files and standalone reading from synthetic VD2 recordings."""

import json
from pathlib import Path
import sys
from threading import Event

import h5py
import numpy as np
import pytest

from utilities.dataio.vd2_spectral_od import SPECTRAL_SUM, read_paired_od
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
from vd2_auto_treatment import enqueue_default_results
from vd2_measurement_protocol import PhaseRequest
from vd2_paired_storage import DarkReference, PairedRecording
from vd2_project_manifest import MANIFEST_NAME, Vd2ProjectManifest, load_manifest, record_paired_project_run


def record_phase(root, sample, phase, image, machine=None):
    path = root / sample / f"{phase}.his"
    request = PhaseRequest(phase, 2, str(root), sample, str(path))
    journal = Vd2ProjectManifest()
    entry = journal.prepare(request)
    path.write_bytes(b"synthetic HIS")
    with h5py.File(path.with_suffix(".h5"), "w") as file:
        file["wavelengths"] = 510.0 + np.arange(image.shape[0])
        file["timedelays"] = np.arange(image.shape[1], dtype=float)
        file["raw_data"] = [image, image]
        file.create_group("metadata").attrs["time_scale"] = "us"
        if machine:
            file["metadata"].attrs["machine_before"] = json.dumps(machine)
    journal.record(request, entry["artifact_id"], "completed")
    return entry["artifact_id"]


@pytest.mark.parametrize("paired", [False, True])
@pytest.mark.parametrize("with_snapshot", [False, True])
def test_completed_recording_saves_two_dats_with_bruit_provenance(tmp_path, paired, with_snapshot):
    machine = {"direct_tango":{"time_range":"200 ns", "camera":{"mcp_gain":0},
               "optics":{"grating":1, "wavelength_nm":400.5,"blaze_wavelength_nm":300}}} if with_snapshot else {}
    manifest = tmp_path / MANIFEST_NAME
    bruit = np.full((6, 40), 10.0)
    base = np.full_like(bruit, 110.0)
    absorption = np.full_like(bruit, 90.0)
    absorption[:, 30:] = 74.0
    bruit_id = record_phase(tmp_path, "Dark", "BRUIT", bruit)
    finished = Event()
    outcome = {}

    def report(**fields):
        outcome.update(fields)
        if outcome["treatment_status"] != "processing":
            finished.set()

    job_id = None
    if paired:
        job_id = "a" * 32
        folder = tmp_path / "Water"
        folder.mkdir()
        source = folder / "Water.h5"
        artifact = load_manifest(manifest)["artifacts"][bruit_id]
        dark = DarkReference(bruit_id, artifact, bruit, (), 510.0 + np.arange(6),
                             np.arange(40, dtype=float), "us", "")
        recording = PairedRecording(source, dark, {}, machine)
        recording.metadata.attrs["spectral_reference"] = json.dumps(
            {"start": 2, "stop": 30, "column_start": 1, "column_stop": 5},
        )
        for index, frame in enumerate([base, absorption, base, absorption]):
            recording.append(frame, index, 100 * index, index % 2)
        recording.file.close()
        record_paired_project_run(tmp_path, "Water", source, {
            "job_id": job_id, "status": "completed", "pairs_recorded": 2, "frames_recorded": 4,
            "stop_reason": "fixed_count", "completed_at": "2026-12-03T00:00:00Z",
            "bruit_artifact_id": bruit_id, "first_map_with_electrons": False, "mode": "fixed",
        })
        with h5py.File(source, "r") as file:
            assert file.get("bruit", getlink=True).filename == "../Dark/BRUIT.h5"
            np.testing.assert_array_equal(file["bruit/raw_data"][0], bruit)
    else:
        record_phase(tmp_path, "Water", "ABSORPTION", absorption, machine)
        enqueue_default_results(manifest, "Water", report)
        assert not outcome
        record_phase(tmp_path, "Water", "BASE", base)

    enqueue_default_results(manifest, "Water", report, paired_run_id=job_id)
    assert finished.wait(10)
    assert outcome["treatment_status"] == "completed", outcome
    stem = "Water_400.5nm_G1_Blaze300_200ns_X0" if with_snapshot else "Water"
    assert Path(outcome["dat_paths"]["averaged"]) == tmp_path / f"{stem}_average.dat"
    assert Path(outcome["dat_paths"][SPECTRAL_SUM]) == tmp_path / f"{stem}_spectral.dat"
    assert not list((tmp_path / "Water").glob("*.dat"))
    averaged = np.loadtxt(outcome["dat_paths"]["averaged"])[1:, 1:]
    spectral = np.loadtxt(outcome["dat_paths"][SPECTRAL_SUM])[1:, 1:]
    np.testing.assert_allclose(averaged[:, :30], np.log10(100 / 80), atol=5e-5)
    np.testing.assert_allclose(spectral[:, :30], 0, atol=5e-5)
    np.testing.assert_allclose(spectral[:, 30:], np.log10(80 / 64), atol=5e-5)
    runs = load_manifest(manifest)["samples"]["Water"]["treatments"]
    assert {run["calc_mode"] for run in runs} == {"averaged", SPECTRAL_SUM}
    assert [run for run in runs if run["calc_mode"] == SPECTRAL_SUM][0]["spectral_reference"]["start"] == (2 if paired else 0)

    if paired:
        # Standalone use also works when only the paired container has been copied.
        (tmp_path / "Dark" / "BRUIT.h5").unlink()
        for mode, expected in (("averaged", averaged), (SPECTRAL_SUM, spectral)):
            data, info = read_paired_od(source, mode)
            np.testing.assert_allclose(data, expected, atol=5e-5)
            assert info.scaling_yunit == "us"
