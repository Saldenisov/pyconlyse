from contextlib import contextmanager
import json
from pathlib import Path
import sys
from threading import Lock
from types import SimpleNamespace

from flask import Blueprint, Flask, request
import numpy as np
import pytest

from DeviceServers.cameras.hamamatsu_streak.live_display import LIVE_DISPLAY_HEADER, alternating_means
from web.backend.vd2_coordinator_api import install_vd2_coordinator_routes
from web.backend.vd2_live_od import calculate_display_od


@pytest.mark.parametrize("rate", [5, 7, 10, 20])
def test_od_needs_two_maps_per_requested_pair_at_any_rate(rate):
    maps = [
        (idx, (round(idx * 1_000_000 / rate), idx, np.full((2, 4), counts, dtype=np.uint16)))
        for idx, counts in enumerate((55, 105, 65, 125, 900), 1)
    ]
    assert alternating_means(maps[:3], 2, 1, True) is None
    _, count, means = alternating_means(maps, 2, 1, True)
    od = calculate_display_od(means, np.full((2, 4), 5), {})
    assert count == 2
    np.testing.assert_allclose(od, 1000 * np.log10(110 / 55), rtol=1e-6)
    _, _, reversed_means = alternating_means(maps, 2, 1, False)
    np.testing.assert_allclose(calculate_display_od(reversed_means, np.full((2, 4), 5), {}), -od, atol=.0002)


def test_spectral_od_removes_pre_pulse_colour_mismatch(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web" / "backend"))
    wave = np.arange(460, 580, 10)
    colour = 10 ** np.linspace(-.11, .13, len(wave))
    absorption, base = np.full((5, len(wave)), 95.), np.full((5, len(wave)), 95.) / colour
    absorption[3:] *= .5
    noise = np.full(absorption.shape, 7)
    means = np.stack((absorption + noise, base + noise))
    result = calculate_display_od(means, noise, {"wavelengths": wave, "center_wavelength_nm": 515},
                                  (0, 3, None, 225))
    np.testing.assert_allclose(result[:3], 0, atol=1e-6)
    np.testing.assert_allclose(result[3:], 1000 * np.log10(2))


@pytest.mark.parametrize("time_range, stage", [("1 us", "measure_flash"), ("50 us", "block_light")])
@pytest.mark.usefixtures("vd2_preview_backend")
def test_live_od_background_collects_once_and_rejects_stale_gain(
    monkeypatch, time_range, stage
):
    app = Flask(__name__)
    routes = Blueprint("vd2", __name__, url_prefix="/vd2")
    state = {
        "state": "RUNNING", "time_range": time_range, "frames": 5, "error": "",
        "optics": {"streak_shutter": "Open", "spectrograph_shutter": "Open"},
        "values": {"dg_output": "On", "delay_burst_mode": "Off"},
        "preview_configuration": {
            "time_range": time_range, "camera": {"roi": [0, 2, 0, 2], "mcp_gain": 0}, "optics": {},
        },
        "live_display": {"od": True, "available": True, "alternating_first_frame": 1,
                         "first_valid_frame": 0, "stream_id": "stream-1"},
    }
    calls = []

    def frames(settings):
        calls.append(settings)
        dark = settings[1] == 0
        image = np.full((2, 2), 5, dtype="<f4") if dark else np.full((2, 2, 2), 55, dtype="<f4")
        encoding = "vd2-od-bruit-v1" if dark else "vd2-od-means-v1"
        return encoding, LIVE_DISPLAY_HEADER.pack(1_500_000, 42, 2, 2, settings[0]) + image.tobytes()

    @contextmanager
    def lamp_recording():
        calls.append("BLOCK")
        yield SimpleNamespace(check=lambda **kwargs: None)

    monkeypatch.setitem(sys.modules, "pump_probe_v0_api", SimpleNamespace(v0_uses_dg645=lambda device: False))
    monkeypatch.setitem(sys.modules, "vd2_direct_recording", SimpleNamespace(
        recording_axes=lambda config: (None, ([499, 501], "spectral", [0, 1]), np.array([0, 1]), {"unit": "us"}),
        reference_calibration_key=lambda axes, config: "reference",
    ))
    lamp = SimpleNamespace(target="lamp", status=lambda: {"relay_requested": True}, recording=lamp_recording,
                           set_manual=lambda enable: calls.append(("ARM", enable)))
    routes.add_url_rule("/preview", view_func=lambda: None)
    routes.add_url_rule("/parameter/alignment_burst", view_func=lambda: None, endpoint="burst", methods=["POST"])

    def coordinator(command, *args):
        if command == "SetAlignmentBurst":
            assert args == (True,)
            state["values"]["delay_burst_mode"] = "On"
            state["live_display"].update(burst_first_frame=8, burst_first_abs=True, first_valid_frame=10)
            return True
        assert command == "GetState"
        return json.dumps(state)

    devices = {
        "coordinator": SimpleNamespace(command_inout=coordinator),
        "ccd": SimpleNamespace(ReadOpticalDensityFrames=frames, SweepFrameCount=5),
    }
    for device in devices.values():
        device.set_timeout_millis = lambda timeout: None
    install_vd2_coordinator_routes(SimpleNamespace(
        pump_probe_vd2_api=routes, VD2_COORDINATOR_DEVICE="coordinator", VD2_COORDINATOR_CCD="ccd",
        DeviceProxy=devices.__getitem__, _preview_lock=Lock(), _preparation_lock=Lock(),
        _serialized_vd2_mutation=lambda fn: fn, _protocol_hardware_phase=lambda: "idle",
        tango_optics=SimpleNamespace(VD2_GRATING_BLAZE_NM={}), _control_error=str,
        camera_serialization_timeout=lambda error: False, _flash_lamp=lamp, DG645_DEVICE="dg",
        _mutation_payload=lambda fields: (request.json, None),
        _approval_or_response=lambda *args: None, _target=lambda *args: args,
        alignment_calibration_key=lambda config, width, height: "axes",
    ))
    app.register_blueprint(routes)
    client = app.test_client()
    display = "/vd2/preview?display=od&average=2&od_method=mean"
    measure = "/vd2/live/od-background"
    missing = client.get(display).json["od_background"]
    assert missing["status"] == stage
    payload = {"action": "measure", "key": missing["key"], "light_blocked": not missing["flash"]}
    if not missing["flash"]:
        assert client.post(measure, json={**payload, "light_blocked": False}).status_code == 409
    else:
        rejected = client.post(measure, json=payload)
        assert rejected.status_code == 409 and rejected.json["code"] == "FLASH_PAUSE_REQUIRED"
        assert calls == []
        assert client.post(measure, json={**payload, "allow_flash_pause": "false"}).status_code == 400
        payload["allow_flash_pause"] = True
    assert client.post(measure, json=payload).status_code == 200
    assert client.post(measure, json=payload).status_code == 200
    if not missing["flash"]:
        assert calls == [[10, 0, 0, 7, 0]]
        assert client.get(display).json["od_background"]["status"] == "restore_light"
        assert client.post(measure, json={"action": "resume", "key": missing["key"]}).status_code == 200
    else:
        assert calls == ["BLOCK", [10, 0, 0, 7, 0], ("ARM", True)]
    visible = client.get(display).json
    assert visible["display_mode"] == "od" and visible["average_samples"] == 2
    assert calls[-1] == [2, 1, 1, 7, 0]
    assert client.post("/vd2/parameter/alignment_burst", json={"value": True}).status_code == 200
    assert client.get(display + "&first_abs=0").json["display_mode"] == "od"
    assert calls[-1] == [2, 8, 1, 10, 1]
    devices["ccd"].ReadOpticalDensityFrames = lambda settings: ("vd2-live-phase-lost", b"")
    interrupted = client.get(display).json
    assert not interrupted["frame_available"] and "interrupted" in interrupted["display_message"]
    state["preview_configuration"]["camera"]["mcp_gain"] = 5
    assert client.post(measure, json=payload).status_code == 409


@pytest.mark.parametrize("origin", [8, 9])
def test_od_uses_burst_origin_even_when_valid_window_begins_on_base(origin):
    # First valid frame is a BASE. Ignore it and use only the next complete pair.
    frames = [(origin+i, (i*100000, i, np.full((1, 1), value, dtype=np.uint16)))
              for i, value in enumerate([8, 99, 50, 100, 8])]
    _, count, means = alternating_means(frames[1:], 1, origin, True)
    assert count == 1
    np.testing.assert_array_equal(means[:, 0, 0], [50, 100])
    assert alternating_means([frames[2], frames[4]], 1, origin, True) is None
