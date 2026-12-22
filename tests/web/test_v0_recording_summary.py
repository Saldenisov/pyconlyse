import sys
from pathlib import Path

import h5py
import numpy as np
import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web" / "backend"))
from pump_probe_v0_processing import TRANCON_GROUPS
from pump_probe_v0_recording_summary import summarize_recording
import pump_probe_v0_api as api


@pytest.mark.parametrize("with_means", [True, False])
def test_peak_excludes_dark_track_zero_divisions_and_isolated_hot_pixels(tmp_path, with_means):
    with h5py.File(tmp_path / "scan.h5", "w") as handle:
        handle["wavelength_nm"] = np.arange(600, 622, 2)
        handle["delay_ps"] = [-5, 0, 5]
        handle["frame_counts"] = [5, 5, 0]
        handle["raw_group_names"] = np.asarray(TRANCON_GROUPS, dtype=h5py.string_dtype())
        handle["metadata/run_status"] = "stopped"
        spectra = np.full((3, 6, 11), 100.0)
        spectra[:, 2:, 3:10] = 900.0
        # Detector II is dark at 618 nm even though detector I is illuminated.
        spectra[:, (3, 5), 9] = 100.0
        if with_means:
            handle["mean_spectra"] = spectra
        else:
            handle["raw_data"] = np.repeat(spectra[:, :, None, :], 5, axis=2)
        od = np.zeros((11, 3))
        od[:3, :] = np.inf
        od[9:, :] = 999.0
        od[:, 2] = 999.0
        od[4, 0] = 1.0
        od[4:7, 1] = [0.049, 0.051, 0.050]
        handle["od"] = od
        summary = summarize_recording(handle)
    assert summary["wavelength_nm"] == [600, 620]
    assert summary["delay_ps"] == [-5, 0]
    assert summary["illuminated_nm"] == [[606, 616]]
    assert summary["peak"] == {"od": pytest.approx(0.050), "wavelength_nm": 610, "delay_ps": 0, "cycles": 5}


def test_dark_diagnostic_does_not_report_absorption(tmp_path):
    with h5py.File(tmp_path / "dark.h5", "w") as handle:
        handle["wavelength_nm"] = [640, 642, 644]
        handle["delay_ps"] = [0]
        handle["frame_counts"] = [5]
        handle["od"] = np.full((3, 1), 100.0)
        handle["metadata/diagnostic_dark"] = True
        summary = summarize_recording(handle)
    assert summary["peak"] is None
    assert summary["peak_reason"].startswith("Dark diagnostic")


def test_summary_endpoint_blocks_active_acquisition(tmp_path, monkeypatch):
    path = tmp_path / "v0_sample.h5"
    with h5py.File(path, "w") as handle:
        handle["wavelength_nm"] = [640, 642, 644]
        handle["delay_ps"] = [0]
        handle["frame_counts"] = [5]
        handle["od"] = [[0.04], [0.05], [0.06]]
        handle["raw_group_names"] = np.asarray(TRANCON_GROUPS, dtype=h5py.string_dtype())
        handle["mean_spectra"] = np.asarray([[[100] * 3, [100] * 3, *([[900] * 3] * 4)]])
    controller = api.PumpProbeV0Controller(hardware_only=True)
    monkeypatch.setattr(api, "_emulator", controller)
    monkeypatch.setenv("PYCONLYSE_PUMP_PROBE_DATA_ROOT", str(tmp_path))
    app = Flask(__name__)
    app.register_blueprint(api.pump_probe_v0_api)
    with app.test_client() as client:
        url = "/api/pump-probe-v0/data/recordings/summary"
        controller._running = True
        assert client.get(url, query_string={"path": str(path)}).status_code == 409
        controller._running = False
        reply = client.get(url, query_string={"path": str(path)})
        assert reply.status_code == 200
        assert reply.json["peak"]["od"] == pytest.approx(0.05)
