"""VD2 camera server selection with in-memory Tango doubles only."""

import json
import struct
import sys
from threading import Lock
from types import SimpleNamespace

import pytest
from flask import Blueprint, Flask, request

from web.backend.vd2_coordinator_api import install_vd2_coordinator_routes


@pytest.fixture
def camera_web(monkeypatch):
    app = Flask(__name__)
    routes = Blueprint("vd2", __name__, url_prefix="/vd2")
    for suffix in ("state", "preview", "recovery/options", "initialize", "parameter/camera_backend"):
        routes.add_url_rule("/" + suffix, endpoint=suffix, methods=["GET", "POST"], view_func=lambda: None)
    state = dict(state="ON", phase="idle", prepared=False, time_range="1 us", error="",
                 camera_backend="dcam", camera_switchable=True, values={})
    events = []

    def command(name, *args):
        if name == "GetState":
            return json.dumps(state)
        events.append(name)
        if name == "SetCameraBackend":
            state["camera_backend"] = args[0]
            return args[0]
        if name.startswith("Prepare"):
            state.update(prepared=True, camera_switchable=False, dark_checkout="Dark" in name)
        if name.startswith("Set"):
            key = {"SetStreakShutter": "streak_shutter", "SetSpectrographShutter": "spectrograph_shutter",
                   "SetStreakMode": "streak_mode"}[name]
            state["values"][key] = args[0]
            return args[0]

    def frame(name):
        events.append(name)
        return "vd2-preview-v1", struct.pack("<qqHHHH", 0, 0, 2, 1, 200, 300)

    def proxy(name):
        state.setdefault("test_proxy_calls", []).append(name)
        def read():
            if state.pop("test_disconnect", False):
                raise RuntimeError("Simulated camera disconnect")
            return frame(name)
        return SimpleNamespace(command_inout=command, set_timeout_millis=lambda _: None,
                               ReadPreviewFrame=read)

    def initialize(steps, *, prepare_optics, restore_direct_clock, dark_checkout=False):
        events.append(("power", dark_checkout))
        return {"device": prepare_optics()}

    monkeypatch.setitem(sys.modules, "pump_probe_v0_api", SimpleNamespace(v0_uses_dg645=lambda _: False))
    monkeypatch.setitem(sys.modules, "v0_experiment_shutdown",
                        SimpleNamespace(SD1="sd1", power_snapshot=lambda _: ([1], [0])))
    api = SimpleNamespace(
        pump_probe_vd2_api=routes, VD2_COORDINATOR_DEVICE="controller", VD2_COORDINATOR_CCD="dcam",
        DG645_DEVICE="dg645", KYMERA_DEVICE="kymera", DeviceProxy=proxy, _preview_lock=Lock(),
        _preparation_lock=Lock(), _serialized_vd2_mutation=lambda fn: fn, _protocol_hardware_phase=lambda: "idle",
        _mutation_payload=lambda _: (request.get_json(), None), _target=lambda *args: args,
        _approval_or_response=lambda *args: None, authorization_required=lambda: False, _control_error=str,
        _progress=lambda *args: None, _initialize_equipment=initialize, camera_serialization_timeout=lambda _: False,
        tango_optics=SimpleNamespace(VD2_GRATING_BLAZE_NM={}, prepare_direct_shutter=lambda _: "Closed"),
    )
    install_vd2_coordinator_routes(api)
    app.register_blueprint(routes)
    return app.test_client(), state, events


def test_preview_reuses_only_readers_and_reconnects_on_the_next_request(camera_web, monkeypatch):
    client, state, _ = camera_web
    now = [0.]
    monkeypatch.setattr("web.backend.vd2_coordinator_api.monotonic", lambda: now[0])
    state["state"] = "RUNNING"
    for now[0] in (0., .1, .2, .4):
        assert client.get("/vd2/preview").json["frame_available"]
    calls = state["test_proxy_calls"]
    assert calls == ["controller", "dcam"]
    assert client.get("/vd2/state").status_code == 200
    assert calls == ["controller", "dcam", "controller"]
    state["test_disconnect"] = True
    assert client.get("/vd2/preview").status_code == 503
    assert client.get("/vd2/preview").json["frame_available"]
    assert calls[3:] == ["controller", "dcam"]
    now[0] += 2
    assert client.get("/vd2/preview").json["frame_available"]
    assert calls[5:] == ["controller", "dcam"]


def test_header_switch_is_shared_by_options_preview_and_preparation(camera_web):
    client, state, events = camera_web
    endpoint = "/vd2/parameter/camera_backend"
    assert client.get("/vd2/state").json["values"]["camera_backend"] == "dcam"
    assert client.post(endpoint, json={"value": "lima"}).json["value"] == "lima"
    assert events == ["SetCameraBackend"]
    assert client.get("/vd2/recovery/options").json["options"]["camera_backend"] == "lima"
    assert client.post("/vd2/initialize", json={}).status_code == 503
    assert client.post("/vd2/initialize", json={"camera_backend": "lima"}).status_code == 400
    assert events == ["SetCameraBackend"]
    response = client.post("/vd2/initialize", json={"camera_backend": "lima", "restore_mode": "dark"})
    assert response.status_code == 200, response.json
    assert response.json["camera_backend"] == "lima"
    assert ("power", True) in events and "PrepareLimaDarkCheckout" in events
    assert "PrepareStandard" not in events
    assert client.post(endpoint, json={"value": "dcam"}).status_code == 409
    state.update(state="RUNNING", phase="live")
    frame = client.get("/vd2/preview").json
    assert frame["frame_available"] and frame["camera_backend"] == "lima" and frame["data_type"] == "LIMA"
    assert events[-1] == "vd2/camera/lima"


def test_prepare_can_select_lima_directly_and_starts_only_after_readback(camera_web):
    client, _, events = camera_web
    response = client.post("/vd2/initialize", json={"camera_backend": "lima", "restore_mode": "dark"})
    assert response.status_code == 200 and response.json["camera_backend"] == "lima"
    assert events[:2] == ["SetCameraBackend", ("power", True)]
    assert "PrepareLimaDarkCheckout" in events


def test_legacy_coordinator_remains_dcam_only(camera_web):
    client, state, events = camera_web
    payload = {"camera_backend": "lima", "restore_mode": "dark"}
    del state["camera_switchable"], state["camera_backend"]
    assert client.post("/vd2/parameter/camera_backend", json={"value": "lima"}).status_code == 409
    assert client.post("/vd2/initialize", json=payload).status_code == 503
    assert not events
    assert client.post("/vd2/initialize", json={}).status_code == 200
    assert ("power", False) in events and "PrepareStandard" in events


def test_lima_unavailable_fails_before_power_and_does_not_fall_back(camera_web):
    client, state, events = camera_web
    state.update(camera_switchable=False)
    response = client.post("/vd2/initialize", json={"camera_backend": "lima", "restore_mode": "dark"})
    assert response.status_code == 503 and "Unprepare" in response.json["error"]
    assert not events
    state.update(state="RUNNING", camera_backend="unknown")
    assert client.get("/vd2/preview").status_code == 503
    assert not events
