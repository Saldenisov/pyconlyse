"""Offline PS90 controller polls with a lost reply after the serial probe."""

import pytest

from tests.device_servers.motion import test_ps90_dispatch_lifecycle

rig = test_ps90_dispatch_lifecycle.rig


@pytest.mark.parametrize("fail_on, expected", [
    ("?ASTAT", ["?SERNUM", "?ASTAT"]),
    ("?CNT1", ["?SERNUM", "?ASTAT", "?CNT1"]),
])
def test_framing_loss_aborts_axis_poll_and_preserves_stop(rig, monkeypatch, fail_on, expected):
    device, wire = rig.device, rig.wire
    device._delay_lines_parameters[2] = dict(device._delay_lines_parameters[1])
    device.follow = {2: object()}
    device._attempt_recover_connection = lambda: pytest.fail("unexpected recovery")
    recv = wire.recv

    def lose_reply(size):
        if wire.commands[-1] == fail_on:
            raise TimeoutError("lost reply")
        return recv(size)

    monkeypatch.setattr(wire, "recv", lose_reply)
    if fail_on == "?ASTAT":
        device.read_position_axis_local = lambda _: pytest.fail("poll continued after status loss")
    result = device.get_controller_status_local()
    device._record_controller_status(result)
    assert "Connection with PS90 is lost" in result
    assert device.get_state() == rig.states.FAULT
    assert device.hardware_connection_state() == "DISCONNECTED"
    assert device.controller_connection_status() == result
    assert device._status_check_fault == 1
    assert device._delay_lines_parameters[1]["state"] == rig.states.FAULT
    assert device.get_pos(1) == 0.5
    assert not device.follow
    assert wire.commands == expected

    # Later polls go through the normal serial-probe failure counter. The
    # driver refuses new queries on this session without touching the socket.
    assert device.get_controller_status_local() == "Connection with PS90 is lost"
    assert device._status_check_fault == 2
    assert device.stop_axis(1) == "0"
    assert wire.commands == expected + ["STOP1"]
    assert device.get_state() == rig.states.FAULT


def test_synchronized_poll_preserves_health_and_refreshes_position(rig):
    rig.wire.before = "200"
    rig.device._status_check_fault = 2
    assert rig.device.get_controller_status_local() == 0
    assert rig.device._status_check_fault == 0
    assert rig.device.get_state() == rig.states.ON
    assert rig.device.get_pos(1) == 1.
    assert rig.wire.commands == ["?SERNUM", "?ASTAT", "?CNT1"]
