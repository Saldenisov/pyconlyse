"""Sample references use simulated detector data. No Tango proxy or lamp is opened."""
from contextlib import contextmanager
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
from flask import Blueprint, Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import vd2_plan_reference as plan
from vd2_cherenkov import detector_image, gains_for_beam, lamp_counts, lamp_reference, next_delay
from vd2_measurement_protocol import Vd2ProtocolError
from vd2_direct_recording import verify_sample_reference
from vd2_project_manifest import fingerprint

TOKEN = "a" * 32
WAVE = np.linspace(490, 610, 80)
TIMES = np.linspace(0, 1, 100) ** 1.05


class Device:
    def __init__(self):
        self.log = []
        self.running = False
        self.lit = self.beam = False
        self.delay = .0022065
        self.sweep = "1 us"
        self.gain = 0
        self.operating = 3
        self.early = True
        self.shift_works = True
        self.detect = True
        self.grating = 2
        self.blocked = True
        self.signal = 1000
        self.position = 4.

    def state(self):
        optics = dict(grating=self.grating, wavelength_nm=550., streak_shutter="Open", spectrograph_shutter="Open")
        camera = dict(mcp_gain=self.gain, roi=[0, 80, 0, 100, 1, 1], exposure_ms=10.)
        return dict(state="RUNNING" if self.running else "ON", phase="live" if self.running else "idle",
                    prepared=True, accelerator_sync=True, dark_checkout=False, camera_backend="dcam",
                    operating_mcp_gain=self.operating, time_range=self.sweep, timing_profile={"ready": True},
                    optics=optics, values=dict(live_mcp_gain_max=30, delay_burst_mode="Off",
                        delay_trigger_mode="Ext. rising", gate_mode="Normal", streak_mode="Operate",
                        streak_trigger_mode="Single"),
                    preview_configuration=dict(camera=camera, optics=optics, time_range=self.sweep,
                        dg_delay_seconds={"a": .002, "e": self.delay}) if self.running else None)

    def command_inout(self, command, value=None):
        if command == "GetState":
            return json.dumps(self.state())
        self.log.append((command, value))
        if command == "SetTimeRange":
            assert not self.running
            self.sweep = value
        elif command == "SetOperatingMcpGain":
            assert not self.running
            self.operating = value
        elif command == "StartAlignmentWithShutters":
            assert self.operating == 0 and not self.lit
            self.running = True
            self.gain = 0
        elif command == "SetMcpGain":
            assert self.running and 0 <= value <= 30
            self.gain = value
        elif command == "StopLive":
            self.running = False
        elif command == "SetDelay":
            assert value[0] == "e" and not self.lit and not self.beam
            self.delay = float(value[1])
            self.early = not self.shift_works
            return self.delay
        else:
            raise AssertionError(command)
        return value

    def image(self):
        image = np.full((100, 80), 100., dtype=np.float32)
        assert self.running
        if self.beam:
            assert not self.lit and 20 <= self.gain <= 30
            if self.detect and self.gain >= 25:
                start = 16 if self.early else 45
                image[start:start + 2, 10:60] += 150
        if self.lit:
            assert not self.beam
            image[:, 15:55] += self.signal * self.gain + 100
        return image

    @contextmanager
    def recording(self):
        self.lit = False
        def enable():
            assert not self.beam
            self.log.append(("ARM", self.gain))
            self.lit = True
        try:
            yield SimpleNamespace(check=lambda **_: SimpleNamespace(relay_requested=self.lit or not self.blocked),
                                  enable=enable)
        finally:
            self.lit = False


@pytest.fixture
def rig(tmp_path, monkeypatch):
    camera = Device()
    monkeypatch.setitem(sys.modules, "pump_probe_v0_api", SimpleNamespace(v0_uses_dg645=lambda _: False))
    monkeypatch.setitem(sys.modules, "treatment_api", SimpleNamespace(_ensure_within_allowed_root=lambda path: path))
    monkeypatch.setattr(plan, "recording_axes", lambda _: ("", (WAVE, "wave", [1, 78]), TIMES, {"id":"time"}))
    monkeypatch.setattr(plan, "collect_background", lambda ccd, **kw: ccd.image())
    routes = Blueprint("sample", __name__)
    api = SimpleNamespace(pump_probe_vd2_api=routes, _mutation_payload=lambda _: (request.json, None),
        _serialized_vd2_mutation=lambda fn: fn, VD2_COORDINATOR_DEVICE="cam", VD2_COORDINATOR_CCD="ccd",
        DG645_DEVICE="dg", _target=lambda *args: args, _approval_or_response=lambda *_: None,
        _protocol_hardware_phase=lambda: "idle", _control_error=str,
        _flash_lamp=SimpleNamespace(target="gate", recording=camera.recording),
        _owis_sample_stage_state=lambda: dict(position_mm=camera.position,state="ON",axis_state="ON"),
        _zaber_stage_state=lambda: {}, _zaber_at_flash_lamp=lambda _: True)
    plan.install_plan_reference(api, lambda *_: camera)
    app = Flask(__name__)
    app.register_blueprint(routes)
    client = app.test_client()
    spec = dict(output_root=str(tmp_path), sample="sample", mm=4., gain=0, automatic=True,
                time_range="2 us", grating=2, wavelength_nm=550., fluorescence=False)
    def step(action, status=200, token=TOKEN):
        camera.beam = action == "beam"
        data = dict(action=action, token=token, spec=spec, operator_confirmed=True)
        response = client.post("/spectral-reference/sample", json=data)
        assert response.status_code == status, response.json
        assert not camera.running and not camera.lit and camera.operating == 3
        return response.json
    return camera, spec, step, api, client


def test_retime_with_matched_darks_and_use_verified_gain(rig, tmp_path):
    camera, spec, step, api, _ = rig
    assert step("dark")["stage"] == "beam"
    first = step("beam")
    assert first["stage"] == "shift" and first["result"]["arrival_row"] == 16
    assert step("shift")["stage"] == "beam"
    assert camera.delay == pytest.approx(.0022065 - (TIMES[44] - TIMES[16])*1e-6, abs=3e-12, rel=0)
    assert step("beam")["stage"] == "finish"
    assert step("finish")["stage"] == "lamp_dark"
    result = step("lamp_dark")["result"]
    assert result["gain"] == 10 and result["pulse"]["gain"] == 25
    assert result["pulse"]["arrival_row"] == 45
    assert result["reference"]["monitor_rows"] == 35 and result["reference"]["monitor_start"] == 5
    assert result["reference"]["center_nm"] == pytest.approx((WAVE[15] + WAVE[54])/2)
    assert [i["counts"] for i in result["lamp_levels"]] == [200, 5200, 10200]
    assert [cmd for cmd, _ in camera.log].count("ARM") == 1
    assert api._sample_reference_for(TOKEN, tmp_path, "sample", 10)["path"] == result["path"]
    linked = SimpleNamespace(cherenkov=result, expected_mcp_gain=10, reference_calibration_key=result["key"])
    camera.running = True
    config = camera.state()["preview_configuration"]
    camera.running = False
    config["camera"]["mcp_gain"] = 10
    verify_sample_reference(config, linked)
    config["camera"]["exposure_ms"] = 25.
    with pytest.raises(Vd2ProtocolError, match="differs"):
        verify_sample_reference(config, linked)
    with pytest.raises(Vd2ProtocolError):
        api._sample_reference_for(TOKEN, tmp_path, "sample", 0)
    with pytest.raises(Vd2ProtocolError):
        api._sample_reference_for(TOKEN, tmp_path, "other", 10)
    path = tmp_path / result["path"]
    assert fingerprint(path)["sha256"] == result["sha256"]
    with h5py.File(path) as h:
        assert set(h) == {"pass_1","pass_2"}
        assert h["pass_1/signal"][16, 15] == h["pass_2/signal"][45, 15] == 150
        assert h["pass_2/lamp_dark"][0,0] == 100
        assert h["pass_2/light"][0, 20] == 10200
        assert json.loads(h["pass_2"].attrs["configuration"])["camera"]["mcp_gain"] == 25
        assert h.attrs["frames_per_mean"] == 10


@pytest.mark.parametrize("fluorescence", [False, True])
def test_manual_gain_and_fluorescence_without_flash(rig, fluorescence):
    camera, spec, step, *_ = rig
    camera.early = False
    spec.update(fluorescence=fluorescence, automatic=False, gain=5)
    step("dark")
    step("beam")
    response = step("finish")
    assert response["stage"] == "ready" and response["result"]["gain"] == 5
    assert bool(response["result"]["reference"]) != fluorescence
    assert ("ARM", 5) in camera.log if not fluorescence else not any(k == "ARM" for k,v in camera.log)
    assert not any(cmd == "SetDelay" for cmd, _ in camera.log)


@pytest.mark.parametrize("error", ["grating", "sweep", "position", "gate", "approval"])
def test_failed_preflight_never_starts_preview(rig, error):
    camera, spec, step, api, _ = rig
    if error == "grating":
        camera.grating = 3
    elif error == "sweep":
        spec["time_range"] = "10 us"
    elif error == "position":
        camera.position = 8.
    elif error == "gate":
        camera.blocked = False
    else:
        api._approval_or_response = lambda *_: ({"success":False}, 409)
    step("dark", 409)
    assert not camera.log


@pytest.mark.parametrize("failure", ["no beam", "early", "no lamp", "stale", "cancel"])
def test_incomplete_reference_cannot_start_measurement(rig, failure):
    camera, spec, step, api, client = rig
    camera.early = failure == "early"
    step("dark")
    if failure == "no beam":
        camera.detect = False
        step("beam", 409)
    elif failure == "early":
        camera.shift_works = False
        step("beam")
        step("shift")
        step("beam", 409)
    elif failure == "no lamp":
        camera.signal = 1
        step("beam")
        failure_report = step("finish", 409)
        assert "Partial Cherenkov saved" in failure_report["error"]
        record, = (Path(spec["output_root"]) / "_Cherenkov").glob("*.h5")
        with h5py.File(record) as h:
            assert json.loads(h.attrs["summary"])["status"] == "incomplete"
            assert h["pass_1/signal"][45, 15] == 150
    elif failure == "stale":
        camera.delay += 1e-7
        step("beam", 409)
    else:
        client.post("/spectral-reference/sample/cancel",json={"token": TOKEN})
        step("beam", 409)
    with pytest.raises(Vd2ProtocolError):
        api._sample_reference_for(TOKEN, spec["output_root"], spec["sample"], 0)


def test_hot_pixel_is_not_a_gain_target_and_empty_rows_cannot_be_used():
    light = np.full((100,80), 200.)
    dark = light.copy()
    light[0,30] = 65535
    assert lamp_counts(light, WAVE, (500,580)) == 200
    assert gains_for_beam(23) == [20,23]
    with pytest.raises(ValueError):
        gains_for_beam(19)
    assert next_delay(TIMES, 40, .002) is None
    with pytest.raises(ValueError):
        lamp_reference(light, dark, WAVE, (42, (500,580)))
    light[15,20:30] = 65535
    with pytest.raises(ValueError):
        detector_image(light, light.shape)
