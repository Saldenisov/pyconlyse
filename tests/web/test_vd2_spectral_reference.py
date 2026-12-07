from contextlib import contextmanager
import json
import sys
from types import SimpleNamespace

from flask import Blueprint, Flask, request
import numpy as np
import pytest

from web.backend import vd2_spectral_reference as reference


@pytest.mark.parametrize("sweep, duration", [("1 us", 1), ("50 us", 50)])
def test_automatic_reference_restores_gain_and_uses_calibrated_pre_pulse(monkeypatch, sweep, duration):
    app = Flask(__name__)
    routes = Blueprint("test_reference", __name__)
    baseline = np.random.default_rng(42).normal(100, 1, (100, 80)).astype(np.float32)
    camera = {"roi": [0, 80, 0, 100, 1, 1], "mcp_gain": 3}
    state = {
        "time_range": sweep, "state": "RUNNING", "prepared": True,
        "preview_configuration": {"time_range": sweep, "camera": camera, "optics": {}},
        "live_display": {"available": True, "stream_id": "stream"},
        "optics": {"streak_shutter": "Open", "spectrograph_shutter": "Open"},
        "values": {"live_mcp_gain_max": 63},
    }
    phase = "dark"
    calls = []

    def command(name, value=None):
        if name == "GetState":
            return json.dumps(state)
        assert name == "SetMcpGain"
        calls.append(value)
        camera["mcp_gain"] = value
        return value

    def image(_):
        result = baseline.copy()
        if phase == "beam":
            assert camera["mcp_gain"] == 35
            result[60:63, 12:48] += 25
            result[61, 70] += 7000
        if phase == "light":
            assert camera["mcp_gain"] == 3
            result[5:55, 12:48] += 200
            result[:5, 65:] += 300
        return result

    @contextmanager
    def recording():
        calls.append("BLOCK")
        yield SimpleNamespace(check=lambda **_: SimpleNamespace(relay_requested=False))

    monkeypatch.setitem(sys.modules, "pump_probe_v0_api", SimpleNamespace(v0_uses_dg645=lambda device: False))
    monkeypatch.setattr(reference, "collect_background", image)
    optics = {"at_flash_lamp": True}
    api = SimpleNamespace(
        pump_probe_vd2_api=routes, VD2_COORDINATOR_DEVICE="coordinator", VD2_COORDINATOR_CCD="ccd",
        DG645_DEVICE="dg", _flash_lamp=SimpleNamespace(target="lamp", recording=recording),
        _serialized_vd2_mutation=lambda fn: fn, _mutation_payload=lambda fields: (request.json, None),
        _protocol_hardware_phase=lambda: "idle", _zaber_stage_state=lambda: optics,
        _owis_sample_stage_state=lambda: {"state": "ON", "axis_state": "ON", "position_mm": 4.5},
        _zaber_at_flash_lamp=lambda stage: stage["at_flash_lamp"], _control_error=str,
        _target=lambda *args: args, _approval_or_response=lambda *args: None,
    )
    proxies = {"coordinator": SimpleNamespace(command_inout=command), "ccd": object()}
    calibration = {"reference_calibration_key": "reference", "wavelengths": np.linspace(400, 600, 80),
                   "timedelays": np.linspace(0, duration, 100)}
    reference.install_spectral_reference_route(api, lambda name, timeout: proxies[name],
                                               lambda *args: {"calibration": calibration})
    app.register_blueprint(routes)
    client = app.test_client()

    def step(action, **kwargs):
        return client.post("/spectral-reference/automatic", json={"action": action, "key": "reference",
                           "operator_confirmed": True, "water_mm": 4.5, **kwargs})

    assert step("dark", operator_confirmed=False).status_code == 400
    optics["at_flash_lamp"] = False
    assert step("dark").status_code == 409
    assert calls == []
    optics["at_flash_lamp"] = True
    dark = step("dark")
    assert dark.status_code == 200 and camera["mcp_gain"] == 3
    assert calls == ["BLOCK", 35, 3]
    token = dark.json["token"]
    assert step("finish", token=token).status_code == 409
    assert step("beam", token="different").status_code == 409
    assert step("beam", token=token, water_mm=0).status_code == 409
    assert step("beam", token=token).status_code == 409  # No Cherenkov yet.
    assert camera["mcp_gain"] == 3
    phase = "beam"
    beam = step("beam", token=token).json
    assert beam["arrival_row"] == 60
    assert (beam["wavelength_min_nm"], beam["wavelength_max_nm"]) == pytest.approx(
        calibration["wavelengths"][[12, 47]])
    assert camera["mcp_gain"] == 3
    phase = "light"
    finished = step("finish", token=token)
    assert finished.status_code == 200
    assert (finished.json["start"], finished.json["stop"]) == (5, 50)
    assert finished.json["arrival_us"] == pytest.approx(duration * 60 / 99)
    assert finished.json["wavelength_min_nm"] == beam["wavelength_min_nm"]
    assert finished.json["wavelength_max_nm"] == beam["wavelength_max_nm"]
    assert step("finish", token=token).status_code == 409


def test_single_bright_pixel_is_not_cherenkov_and_dark_rows_are_not_a_reference():
    dark = np.zeros((60, 80))
    beam = dark.copy()
    beam[35, 15] = 9000
    wavelengths = np.linspace(400, 600, 80)
    with pytest.raises(ValueError, match="No clear Cherenkov signal"):
        reference.detect_cherenkov(beam, dark, wavelengths)
    with pytest.raises(ValueError, match="No illuminated pre-pulse window"):
        reference.reference_window(dark, dark, wavelengths, (480, 555), 35)
    with pytest.raises(ValueError, match="no pre-pulse reference window"):
        reference.reference_window(dark, dark, wavelengths, (480, 555), 11)


def test_spectral_band_can_exceed_fixed_default_on_a_descending_axis():
    dark = np.zeros((60, 80))
    beam = dark.copy()
    wavelengths = np.linspace(800, 360, 80)
    beam[35:38, 6:70] += 40
    beam[35:38, 30:32] = 0
    arrival, band = reference.detect_cherenkov(beam, dark, wavelengths)
    assert arrival == 35
    assert band == (wavelengths[69], wavelengths[6])
    assert band[1] - band[0] > 225


def test_failed_capture_restores_normal_gain(monkeypatch):
    changes = []

    def fail(_):
        raise RuntimeError("Frame timeout")

    monkeypatch.setattr(reference, "collect_background", fail)
    camera = SimpleNamespace(command_inout=lambda name, gain: changes.append(gain) or gain)
    with pytest.raises(RuntimeError, match="Frame timeout"):
        reference._mean_at_gain(camera, object(), 35, 3)
    assert changes == [35, 3]


def test_water_move_verifies_travel_current_sample_and_final_position():
    calls = []
    stage = {"state": "ON", "axis_state": "ON", "position_mm": 13., "minimum_mm": -1., "maximum_mm": 20.}
    api = SimpleNamespace(OWIS_SAMPLE_AXIS=2, OWIS_SAMPLE_DEVICE="owis", _owis_sample_stage_state=lambda: stage)

    def command(name, args):
        calls.append((name, args))
        stage["position_mm"] = args[1]
        return 0

    proxy = lambda name, timeout: SimpleNamespace(command_inout=command)
    with pytest.raises(ValueError, match="within"):
        reference._move_reference_sample(api, proxy, -3, 13)
    with pytest.raises(ValueError, match="position changed"):
        reference._move_reference_sample(api, proxy, 0, 12)
    assert not calls
    assert reference._move_reference_sample(api, proxy, 0, 13) == 0
    assert reference._move_reference_sample(api, proxy, 0, 13) == 0
    assert reference._move_reference_sample(api, proxy, 13, 0) == 13
    assert calls == [("move_axis", [2, 0]), ("move_axis", [2, 13])]
