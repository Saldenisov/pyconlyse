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
    for method, paths in (
        ("GET", ("state", "runtime/state", "preview", "recovery/options")),
        ("POST", ("initialize", "deinitialize", "parameter/<name>")),
    ):
        for suffix in paths:
            routes.add_url_rule("/" + suffix, endpoint=suffix, methods=[method], view_func=lambda: None)
    state = dict(state="ON", phase="idle", prepared=False, time_range="1 us", error="",
                 camera_backend="dcam", camera_switchable=True, values={})
    events = []

    def command(name, *args):
        if name == "GetState":
            if state.pop("test_state_timeout", False):
                raise TimeoutError("busy")
            return json.dumps(state)
        events.append(name)
        if name == state.get("test_command_disconnect"):
            raise RuntimeError("Simulated coordinator disconnect")
        if name == state.get("test_reject"):
            return "unverified"
        if name == "StopLive" and not state.get("test_still_busy"):
            state.update(state="ON", phase="idle")
        if name == "SetTimeRange":
            state["time_range"] = args[0]
            return args[0]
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

    def shutdown(steps, *, shutdown_optics):
        events.append("shutdown")
        shutdown_optics()
        events.append("power off")
        return {"steps": steps}

    monkeypatch.setitem(sys.modules, "pump_probe_v0_api", SimpleNamespace(v0_uses_dg645=lambda _: False))
    monkeypatch.setitem(sys.modules, "v0_experiment_shutdown",
                        SimpleNamespace(SD1="sd1", power_snapshot=lambda _: ([1], [0])))
    api = SimpleNamespace(
        pump_probe_vd2_api=routes, VD2_COORDINATOR_DEVICE="controller", VD2_COORDINATOR_CCD="dcam",
        DG645_DEVICE="dg645", KYMERA_DEVICE="kymera", DeviceProxy=proxy, _preview_lock=Lock(),
        _preparation_lock=Lock(), _serialized_vd2_mutation=lambda fn: fn, _protocol_hardware_phase=lambda: "idle",
        _mutation_payload=lambda _: (request.get_json(), None), _target=lambda *args: args,
        _approval_or_response=lambda *args: None, authorization_required=lambda: False, _control_error=str,
        _progress=lambda *args, **kwargs: None, _initialize_equipment=initialize, _shutdown_equipment=shutdown,
        camera_serialization_timeout=lambda _: False,
        tango_optics=SimpleNamespace(VD2_GRATING_BLAZE_NM={}, prepare_direct_shutter=lambda _: "Closed"),
    )
    app.extensions["coordinator_rig"] = api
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


@pytest.mark.parametrize("phase", ["live", "waiting_for_trigger"])
def test_preparing_from_live_verifies_shutters_and_focus_before_and_after_power(camera_web, phase):
    client, state, events = camera_web
    state.update(state="RUNNING", phase=phase)
    response = client.post("/vd2/initialize", json={"restore_mode": "alignment"})
    assert response.status_code == 200 and response.json["restored"]["ui"]["tab"] == "alignment"
    assert events == ["StopLive", "SetStreakShutter", "SetSpectrographShutter", "SetStreakMode",
                      ("power", False), "SetStreakShutter", "SetSpectrographShutter",
                      "PrepareStandard", "SetTimeRange", "SetStreakMode"]


@pytest.mark.parametrize("failure,expected", [
    ("test_still_busy", ["StopLive"]),
    ("SetStreakShutter", ["StopLive", "SetStreakShutter"]),
    ("SetSpectrographShutter", ["StopLive", "SetStreakShutter", "SetSpectrographShutter"]),
    ("SetStreakMode", ["StopLive", "SetStreakShutter", "SetSpectrographShutter", "SetStreakMode"]),
])
def test_unconfirmed_live_stop_or_optics_prevents_power_callback(camera_web, failure, expected):
    client, state, events = camera_web
    state.update(state="RUNNING", phase="live", test_reject=failure, test_still_busy=failure == "test_still_busy")
    assert client.post("/vd2/initialize", json={}).status_code == 503
    assert events == expected
    assert not client.application.extensions["coordinator_rig"]._preparation_lock.locked()


@pytest.mark.parametrize("method", ["initialize", "deinitialize"])
def test_shared_dg645_owner_blocks_equipment_callbacks(camera_web, monkeypatch, method):
    client, _, events = camera_web
    monkeypatch.setattr(sys.modules["pump_probe_v0_api"], "v0_uses_dg645", lambda _: True)
    response = client.post("/vd2/" + method, json={}, headers={"X-VD2-Zero-Voltage-Confirmed": "true"})
    assert response.status_code == 503 and "shared DG645 retained" in response.json["error"]
    assert events == []


def test_background_lifecycle_runs_validated_intent_outside_http_request(camera_web):
    client, _, events = camera_web
    api = client.application.extensions["coordinator_rig"]
    actions = []

    def background(operation, action, intent):
        actions.append(action)
        return {"operation": operation, "intent": intent}

    api._start_lifecycle = background
    response = client.post("/vd2/initialize?background=1", json={"restore_mode": "dark", "camera_backend": "lima"})
    assert response.json == {"operation": "prepare", "intent": {"restore_mode": "dark", "camera_backend": "lima"}}
    assert not events
    assert actions.pop()([])["camera_backend"] == "lima"
    assert events[:2] == ["SetCameraBackend", ("power", True)]


@pytest.mark.parametrize("path", ["state", "runtime/state", "preview"])
def test_deferred_status_and_timeout_do_not_write_or_retry(camera_web, path):
    client, state, events = camera_web
    api = client.application.extensions["coordinator_rig"]
    with api._preparation_lock:
        deferred = client.get("/vd2/" + path)
    assert deferred.status_code == 200 and not state.get("test_proxy_calls")
    state["test_state_timeout"] = True
    api.camera_serialization_timeout = lambda exc: isinstance(exc, TimeoutError)
    response = client.get("/vd2/" + path)
    assert response.status_code == 200 and response.json == deferred.json
    assert state["test_proxy_calls"] == ["controller"]
    assert not events


@pytest.mark.parametrize("disconnect", [False, True])
def test_shutdown_requires_unprepare_before_power_off_and_releases_lock(camera_web, disconnect):
    client, state, events = camera_web
    api = client.application.extensions["coordinator_rig"]
    if disconnect:
        state["test_command_disconnect"] = "Unprepare"
    response = client.post("/vd2/deinitialize", json={}, headers={"X-VD2-Zero-Voltage-Confirmed": "true"})
    assert not api._preparation_lock.locked()
    if disconnect:
        assert response.status_code == 503
        assert response.json == {"success": False, "error": "Simulated coordinator disconnect", "steps": []}
        assert events == ["shutdown", "Unprepare"]
    else:
        assert response.status_code == 200 and response.json["readout_backend"] == "tango"
        assert response.json["steps"][0]["step"] == "Direct Tango optical shutdown"
        assert events == ["shutdown", "Unprepare", "power off"]


def test_scope_timeout_preserves_prepared_optics_and_reports_warning(camera_web, monkeypatch):
    client, _, events = camera_web
    monkeypatch.setattr("web.backend.vd2_scope_prepare.BOOT_SECONDS", 0)
    response = client.post("/vd2/initialize", json={"prepare_scope": True})
    assert response.status_code == 200 and response.json["device"]["coordinator"]["prepared"]
    assert response.json["wavesurfer_ready"] is False
    assert "WaveSurfer 10 not verified" in response.json["warnings"][0]
    assert events == [("power", False), "SetStreakShutter", "SetSpectrographShutter", "PrepareStandard", "SetStreakMode"]


@pytest.mark.parametrize("payload", [
    {"prepare_scope": 1},
    {"prepare_scope": True, "restore_mode": "dark"},
    {"restore_mode": "alignment", "camera_backend": "lima"},
    {"restore_id": "previous"},
])
def test_invalid_prepare_never_schedules_or_contacts_equipment(camera_web, payload):
    client, state, events = camera_web
    response = client.post("/vd2/initialize?background=1", json=payload)
    assert response.status_code == 400 and not response.json["success"]
    assert not state.get("test_proxy_calls") and not events


@pytest.mark.parametrize("parameter,value,error", [
    ("mcp_gain", 3.5, "An integer parameter value is required"),
    ("measurement_rate", True, "A parameter value is required"),
    ("dg645_burst", "false", "Choose value true or false"),
    ("gate_mode", "Auto", "Choose one of Normal, Gate, Open Fixed"),
])
def test_invalid_parameter_never_contacts_coordinator(camera_web, parameter, value, error):
    client, state, events = camera_web
    response = client.post("/vd2/parameter/" + parameter, json={"value": value})
    assert response.status_code == 400 and response.json == {"success": False, "error": error}
    assert not state.get("test_proxy_calls") and not events


def test_runtime_preserves_live_readback_and_persisted_gain_without_writes(camera_web):
    client, state, events = camera_web
    state.update(state="RUNNING", phase="live", operating_mcp_gain=17,
                 optics={"streak_mode": "Operate"}, values={"streak_mode": "Focus", "operating_mcp_gain": 0,
                                                          "live_exposure_time": "12 ms"})
    response = client.get("/vd2/runtime/state")
    assert response.status_code == 200
    device = response.json["device"]
    assert device["acquisition_status"] == "busy" and device["acquisition_mode"] == "Live"
    assert device["values"]["operating_mcp_gain"] == 17
    assert device["values"]["streak_mode"] == "Focus"
    assert device["values"]["live_exposure_time"] == "12 ms"
    assert state["test_proxy_calls"] == ["controller"] and not events
