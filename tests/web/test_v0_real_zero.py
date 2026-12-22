import json
import sys
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
from flask import Blueprint, Flask
from scipy.special import ndtr

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))

import pump_probe_v0_real_zero as calibration


def water_step(delay, arrival, amplitude=0.024):
    sigma = calibration.GAUSSIAN_FWHM_PS / np.sqrt(8 * np.log(2))
    return 0.001 + amplitude * ndtr((np.asarray(delay) - arrival) / sigma)


def test_coarse_symmetric_ps_around_estimate_respects_signed_stage_limits():
    coarse = calibration.stage_plan("coarse", center_ps=465)
    assert coarse["plan"]["delays_ps"] == list(range(-300, 301, 50))
    assert coarse["plan"]["positions_mm"][0] == pytest.approx(-165 * calibration.MM_PER_PS)
    assert coarse["plan"]["positions_mm"][-1] == pytest.approx(-765 * calibration.MM_PER_PS)
    with pytest.raises(ValueError, match="stage limits"):
        calibration.stage_plan("coarse", center_ps=-1400)
    with pytest.raises(ValueError, match="finite"):
        calibration.stage_plan("coarse", center_ps=float("inf"))


@pytest.mark.parametrize("sense", [1, -1])
def test_fit_recovers_the_center_of_the_gaussian_broadened_edge(sense):
    axis = np.arange(-30, 31)
    rng = np.random.default_rng(42)
    noisy_signal = water_step(axis, 3.4, amplitude=sense * 0.024) + rng.normal(0, 0.00015, axis.size)
    fit = calibration.fit_water_onset(axis, noisy_signal)
    assert fit["arrival_delay_ps"] == pytest.approx(3.4, abs=0.3)
    assert np.sign(fit["amplitude_od"]) == sense


@pytest.mark.parametrize("signal", [np.zeros(61), np.linspace(0.0, 0.01, 61), water_step(np.arange(-30, 31), 27)])
def test_no_arbitrary_zero_for_dark_drift_or_unbracketed_edge(signal):
    with pytest.raises(ValueError, match="onset"):
        calibration.fit_water_onset(np.arange(-30, 31), signal)


def test_invalid_or_unilluminated_wavelength_band_is_rejected():
    with pytest.raises(ValueError, match="water band"):
        calibration.water_kinetics(np.arange(480.0, 580.0), np.ones((100, 8)))
    od = np.ones((51, 8))
    od[10:41, 5] = np.inf
    with pytest.raises(ValueError, match="finite OD"):
        calibration.water_kinetics(np.arange(625.0, 676.0), od)


@pytest.fixture
def calibration_api(tmp_path):
    blueprint = Blueprint("calibration", __name__)
    fake = SimpleNamespace(
        pump_probe_v0_api=blueprint,
        _is_data_path_allowed=lambda path: Path(path).resolve().is_relative_to(tmp_path),
        _native_run_directory=lambda path: Path(path),
        _data_file_suffix=lambda path: Path(path).suffix,
    )
    calibration.bind(fake)
    app = Flask(__name__)
    app.register_blueprint(blueprint)
    return app.test_client()


def write_pass(directory, pending, true_zero, *, sample_name=None, confirmed_faraday=True):
    plan = pending["plan"]
    delays = np.asarray(plan["delays_ps"])
    signal = water_step(delays + plan["real_zero_ps"], true_zero)
    wavelengths = np.arange(625.0, 676.0)
    path = directory / (pending["stage"] + ".h5")
    config = {
        "mode": "tango",
        "sample_name": sample_name or pending["sample_name"],
        "tango_profile": {"commissioned": True},
        "tango_run_plan": {"dg645": {"recall_slot": 8},
                           "real_zero_session": pending["sample_name"].split("-")[3]},
        "run_conditions": {"faraday_verified_open": confirmed_faraday},
        "hardware_config": {"control_mode": "tango"},
    }
    with h5py.File(path, "w") as data:
        data["metadata/run_status"] = "completed"
        data["metadata/config_json"] = json.dumps(config)
        data["metadata/scan_plan_fingerprint"] = plan["fingerprint"]
        data["metadata/run_id"] = "run-" + pending["stage"]
        data["frame_counts"] = np.full(delays.shape, plan["shots_per_point"])
        data["delay_ps"] = delays
        data["position_mm"] = plan["positions_mm"]
        data["wavelength_nm"] = wavelengths
        data["od"] = np.broadcast_to(signal, (wavelengths.size, delays.size))
    return path


def test_three_h5_passes_produce_recoverable_calibration(calibration_api, tmp_path):
    base = {"folder": str(tmp_path), "center_ps": 465}
    assert calibration_api.post("/real-zero/start", json=base).status_code == 400
    response = calibration_api.post("/real-zero/start", json={**base, "water_and_beam_confirmed": True})
    assert response.status_code == 200
    session = response.get_json()
    manifest = tmp_path / session["manifest"]
    assert json.loads(manifest.read_text())["status"] == "acquiring"

    expected = [("coarse", 50, 1, 13), ("refine", 2, 1, 31), ("fine", 1, 3, 61)]
    for step, step_ps, shots, points in expected:
        pending = session["pending"]
        assert pending["stage"] == step
        assert abs(pending["settings"]["delay_step_ps"]) == step_ps
        assert pending["plan"]["shots_per_point"] == shots
        assert len(pending["plan"]["delays_ps"]) == points
        path = write_pass(tmp_path, pending, 468.2)
        payload = {**base, "session": session["session"], "h5_path": str(path)}
        response = calibration_api.post("/real-zero/advance", json=payload)
        assert response.status_code == 200, response.get_json()
        session = response.get_json()
        assert calibration_api.post("/real-zero/advance", json=payload).get_json() == session

    assert session["status"] == "completed"
    assert session["real_zero"]["real_zero_ps"] == 468.2
    assert session["real_zero"]["position_mm"] == pytest.approx(-35.09, abs=0.02)
    assert session["real_zero"]["wraparound"]["relative_delay_window_ps"] == [-30, 30]
    saved = json.loads(manifest.read_text())
    assert saved["real_zero"] == session["real_zero"]
    assert [entry["h5"] for entry in saved["passes"]] == ["coarse.h5", "refine.h5", "fine.h5"]
    assert saved["passes"][-1]["dg645"] == {"recall_slot": 8}
    project = tmp_path / "manifest.json"
    project.write_text(json.dumps({"runs": [{"id": "existing"}]}))
    reply = calibration_api.post("/real-zero/save", json={"folder": str(tmp_path), "session": session["session"]})
    assert reply.status_code == 200
    updated = json.loads(project.read_text())
    assert updated["runs"] == [{"id": "existing"}]
    assert updated["real_zero"]["real_zero_ps"] == updated["real_zero"]["value_ps"] == 468.2
    assert updated["real_zero"]["wavelength_band_nm"] == [640, 660]
    assert updated["real_zero"]["source"] == manifest.name


def test_unrelated_h5_cannot_update_real_zero(calibration_api, tmp_path):
    base = {"folder": str(tmp_path)}
    session = calibration_api.post("/real-zero/start", json={**base, "water_and_beam_confirmed": True}).get_json()
    wrong = write_pass(tmp_path, session["pending"], -468.2, sample_name="different experiment")
    reply = calibration_api.post("/real-zero/advance", json={**base, "session": session["session"], "h5_path": str(wrong)})
    assert reply.status_code == 400
    assert "does not match" in reply.get_json()["error"]
    saved = json.loads((tmp_path / session["manifest"]).read_text())
    assert "real_zero" not in saved and saved["status"] == "failed"


def test_stopping_calibration_updates_manifest_without_publishing_a_zero(calibration_api, tmp_path):
    base = {"folder": str(tmp_path)}
    session = calibration_api.post("/real-zero/start", json={**base, "water_and_beam_confirmed": True}).get_json()
    result = calibration_api.post("/real-zero/stop", json={**base, "session": session["session"]}).get_json()
    assert result["status"] == "stopped"
    saved = json.loads((tmp_path / session["manifest"]).read_text())
    assert saved["status"] == "stopped" and "real_zero" not in saved
    assert "finished_at_utc" in saved
