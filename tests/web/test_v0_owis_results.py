"""V0 motion outcomes and timestamped settling with offline Tango proxies."""

from types import SimpleNamespace

import pytest

from tests.web import test_trancon_tango_api
from tests.web.test_trancon_tango_api import finished, start
from tests.web.test_trancon_tango_transport import adapter, commands
from pump_probe_v0_tango import require_owis_success

rig = test_trancon_tango_api.rig


@pytest.mark.parametrize("reply", [None, True, 0, 0.0, "", "0", " 0.0 "])
def test_legacy_acknowledgements(reply):
    require_owis_success("move_axis", reply)


@pytest.mark.parametrize("reply", [False, 1, "backend move_axis failed: PS90 motion not dispatched"])
@pytest.mark.parametrize("route, axis_name, target", [
    ("stage", "delay_line_axis", "_set_position_mm"),
    ("sample-stage", "sample_stage_axis", "_sample_set_position_mm"),
])
def test_manual_move_and_stop_propagate_failures(rig, monkeypatch, reply, route, axis_name, target):
    calls = []

    def command(name, argument):
        calls.append((name, argument))
        return reply

    monkeypatch.setattr(rig.stage, "command_inout", command)
    initial = getattr(rig.controller, target)
    axis = rig.controller._hardware_config[axis_name]
    for action in ("move", "stop"):
        response = rig.client.post(f"/api/pump-probe-v0/{route}/{action}", json={"position_mm": 1.5})
        assert response.status_code == 400
        assert response.get_json()["error"] == f"OWIS {action}_axis failed: {reply}"
        assert getattr(rig.controller, target) == initial
    assert calls == [("move_axis", [float(axis), 1.5]), ("stop_axis", axis)]


@pytest.mark.parametrize("reply", [
    "backend move_axis failed: PS90 motion unconfirmed: API_DeviceTimedOut",
    "backend move_axis failed: PS90 motion not dispatched",
    TimeoutError("PS90 motion unconfirmed: API_CommandTimedOut"),
])
def test_explicit_failure_cannot_be_overridden_by_at_target_cache(rig, monkeypatch, reply):
    command = rig.stage.command_inout

    def fail(name, argument):
        command(name, argument)
        if name == "move_axis":
            if isinstance(reply, Exception):
                raise reply
            return reply
        return "backend stop_axis failed: stop unverified"

    monkeypatch.setattr(rig.stage, "command_inout", fail)
    start(rig)
    run = finished(rig)["run"]
    assert run["status"] == "fault"
    assert str(reply) in run["error"] and "stop unverified" in run["error"]
    assert rig.calls.count("move_axis") == rig.calls.count("stop_axis") == 1
    assert "read:states" not in rig.calls
    assert not rig.camera.requests


def test_cleanup_failure_faults_an_otherwise_complete_scan(rig, monkeypatch):
    command = rig.stage.command_inout

    def fail_stop(name, argument):
        command(name, argument)
        return "backend stop_axis failed" if name == "stop_axis" else "0"

    monkeypatch.setattr(rig.stage, "command_inout", fail_stop)
    start(rig)
    run = finished(rig)["run"]
    assert run["artifacts"]["frame_counts"] == [2, 2, 2]
    assert run["status"] == "fault" and "backend stop_axis failed" in run["error"]
    assert rig.calls.count("stop_axis") == 1


@pytest.mark.parametrize("samples", [1, 2, 3])
def test_polled_samples_must_advance_past_initial_and_previous_readbacks(samples):
    value, _, stage, stop, log = adapter()
    value.open()
    value.profile.update(settled_samples=samples, poll_interval_s=.02, move_timeout_s=2.)
    read = stage.read_attribute

    def polled(name):
        sample = read(name)
        stamp = int(stop.clock.now / .5)
        sample.time = SimpleNamespace(totime=lambda: stamp)
        return sample

    stage.read_attribute = polled
    assert value.move_to(0) == 0.
    assert .5 * samples <= stop.clock.now < .5 * samples + .03
    assert len(commands(log, "move_axis")) == 1


@pytest.mark.parametrize("frozen", ["positions", "states"])
def test_one_frozen_attribute_cannot_confirm_motion_after_lost_reply(frozen):
    value, _, stage, stop, log = adapter()
    value.open()
    read, command = stage.read_attribute, stage.command_inout

    def polled(name):
        sample = read(name)
        sample.time = 1 if name == frozen else 1 + stop.clock.now
        return sample

    def lost_reply(name, argument):
        command(name, argument)
        if name == "move_axis":
            raise TimeoutError("reply lost")

    stage.read_attribute, stage.command_inout = polled, lost_reply
    with pytest.raises(TimeoutError, match="did not settle"):
        value.move_to(0)
    value.close()
    assert len(commands(log, "move_axis")) == len(commands(log, "stop_axis")) == 1


def test_invalid_initial_attribute_prevents_motion():
    value, _, stage, _, log = adapter()
    value.open()
    stage.read_attribute = lambda name: SimpleNamespace(value={3: 0.}, quality="AttrQuality.ATTR_INVALID")
    with pytest.raises(ValueError, match="Invalid OWIS positions"):
        value.move_to(0)
    value.close()
    assert not commands(log, "move_axis") and not commands(log, "stop_axis")
