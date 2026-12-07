"""Exercise the lamp handoff without operating the trigger, lamp, or mirror."""

import json
import sys
from threading import Lock
from types import SimpleNamespace

from flask import Blueprint, Flask, request
import pytest

from web.backend.vd2_coordinator_api import install_vd2_coordinator_routes


@pytest.fixture
def switch_rig():
    app = Flask(__name__)
    routes = Blueprint("vd2", __name__, url_prefix="/vd2")
    routes.add_url_rule("/parameter/time_range", methods=["POST"], view_func=lambda: None)
    routes.add_url_rule("/parameter/alignment_burst", methods=["POST"], view_func=lambda: None,
                        endpoint="legacy_alignment_burst")
    # The coordinator intercepts this direct route, including when legacy routes also exist.
    stage = dict(state="ON", position_mm=0, minimum_mm=0, maximum_mm=54)
    camera = dict(state="RUNNING", phase="live", prepared=True, time_range="5 us", error="")
    lamp = dict(managed=False, relay_requested=True, error="")
    events = []

    def camera_command(action, *args):
        if action == "GetState":
            return json.dumps(camera)
        events.append((action, *args))
        if action == "StopLive":
            camera.update(state="ON", phase="idle")
        if action == "SetTimeRange":
            camera["time_range"] = args[0]
            return args[0]
        if action == "StartAlignmentWithShutters":
            camera.update(state="RUNNING", phase="live", optics={"streak_shutter": "Open",
                                                                "spectrograph_shutter": "Open"})
        if action == "SetAlignmentBurst":
            return args[0]

    def move(name, target):
        events.append((name, target))
        stage["state"] = "MOVING"

    def block(enabled):
        events.append(("BLOCK", enabled))
        if lamp["error"]:
            raise RuntimeError(lamp["error"])
        lamp["relay_requested"] = enabled

    devices = {
        "coordinator": SimpleNamespace(set_timeout_millis=lambda _: None, command_inout=camera_command),
        "zaber": SimpleNamespace(set_timeout_millis=lambda _: None, command_inout=move),
    }
    api = SimpleNamespace(
        pump_probe_vd2_api=routes, VD2_COORDINATOR_DEVICE="coordinator", ZABER_STAGE_DEVICE="zaber",
        DG645_DEVICE="dg645",
        ZABER_CONTINUOUS_LAMP_MM=50.0, ZABER_PRESET_TOLERANCE_MM=0.05, DeviceProxy=devices.__getitem__,
        _flash_lamp=SimpleNamespace(target="gate", set_manual=block, status=lamp.copy),
        _preview_lock=Lock(), _zaber_stage_state=stage.copy, _protocol_hardware_phase=lambda: "idle",
        _serialized_vd2_mutation=lambda fn: fn, _mutation_payload=lambda _: (request.get_json(), None),
        _target=lambda *args: args, _approval_or_response=lambda *args: None,
        tango_optics=SimpleNamespace(VD2_GRATING_BLAZE_NM={}), _control_error=str,
    )
    install_vd2_coordinator_routes(api)
    app.register_blueprint(routes)
    return app.test_client(), events, camera, lamp, stage


def test_confirmed_handoff_stops_live_and_blocks_before_range_then_moves(switch_rig):
    client, events, _, _, _ = switch_rig
    reply = client.post("/vd2/parameter/time_range", json={"value": "50 us", "deactivate_flash": True})
    assert reply.status_code == 200 and reply.json["values"]["time_range"] == "50 us"
    assert events == [("StopLive",), ("BLOCK", False), ("SetTimeRange", "50 us")]

    moved = client.post("/vd2/alignment/continuous-lamp", json={})
    assert moved.status_code == 202
    assert moved.json["zaber_mirror"]["state"] == "MOVING"
    assert events[-1] == ("MoveAbsoluteMm", 50.0)


def test_failed_block_does_not_change_range(switch_rig):
    client, events, camera, lamp, _ = switch_rig
    lamp["error"] = "No BLOCK acknowledgment"
    reply = client.post("/vd2/parameter/time_range", json={"value": "50 us", "deactivate_flash": True})
    assert reply.status_code == 503
    assert events == [("StopLive",), ("BLOCK", False)]
    assert camera["time_range"] == "5 us"


def test_confirmed_alignment_has_a_post_route_and_can_enable_burst(switch_rig, monkeypatch):
    client, events, camera, _, _ = switch_rig
    camera.update(state="ON", phase="idle")
    monkeypatch.setitem(sys.modules, "pump_probe_v0_api", SimpleNamespace(v0_uses_dg645=lambda _: False))

    started = client.post("/vd2/alignment/confirmed-start", json={})
    assert started.status_code == 200
    assert started.json["acquisition_status"] == "busy"
    assert started.json["values"]["streak_shutter"] == "Open"
    enabled = client.post("/vd2/parameter/alignment_burst", json={"value": True})
    assert enabled.status_code == 200 and enabled.json["value"] is True
    assert events == [("StartAlignmentWithShutters",), ("SetAlignmentBurst", True)]


def test_confirmed_alignment_does_not_touch_dg645_owned_by_v0(switch_rig, monkeypatch):
    client, events, _, _, _ = switch_rig
    monkeypatch.setitem(sys.modules, "pump_probe_v0_api", SimpleNamespace(v0_uses_dg645=lambda _: True))
    result = client.post("/vd2/alignment/confirmed-start", json={})
    assert result.status_code == 409
    assert result.json["error"] == "DG645 is in use by Pump Probe V0"
    assert events == []


@pytest.mark.parametrize("clock, blocked, limit", [("5 us", True, 54), ("50 us", False, 54), ("50 us", True, 45)])
def test_mirror_handoff_requires_long_sweep_blocked_gate_and_safe_travel(switch_rig, clock, blocked, limit):
    client, events, camera, lamp, stage = switch_rig
    camera.update(state="ON", phase="idle", time_range=clock)
    lamp["relay_requested"] = not blocked
    stage["maximum_mm"] = limit
    reply = client.post("/vd2/alignment/continuous-lamp", json={})
    assert reply.status_code == 409
    assert events == []
