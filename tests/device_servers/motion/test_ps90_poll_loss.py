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


@pytest.fixture
def three_axes(rig):
    for axis in (2, 3):
        rig.device._delay_lines_parameters[axis] = dict(rig.device._delay_lines_parameters[1])
        rig.device.lib._microsteps[axis] = 1
    original = rig.wire.recv
    rig.wire.vector = "RRRMUUUUU"

    def recv(size):
        cmd = rig.wire.commands[-1]
        if cmd == "?ASTAT":
            return (rig.wire.vector + "\r").encode("ascii")
        if cmd.startswith("?CNT"):
            return f"{200 * int(cmd[-1])}\r".encode("ascii")
        return original(size)

    rig.wire.recv = recv
    return rig


def test_idle_poll_shares_one_vector_but_refreshes_each_count_and_each_poll(three_axes):
    device, wire = three_axes.device, three_axes.wire
    cycle = ["?SERNUM", "?ASTAT", "?CNT1", "?CNT2", "?CNT3"]
    for _ in range(2):
        assert device.get_controller_status_local() == 0
        assert [device.get_pos(i) for i in (1, 2, 3)] == [1., 2., 3.]
    assert wire.commands == cycle * 2
    # A direct status request must not receive the previous poll's ready bit.
    wire.vector = "RRO"
    assert device.get_status_axis_local(3) == 0
    assert device._delay_lines_parameters[3]["state"] == three_axes.states.INIT
    assert wire.commands == cycle * 2 + ["?ASTAT"]


@pytest.mark.parametrize("operation", [
    "follow", "_active_axis_motion_operation_ids", "_axis_stop_in_progress"
])
def test_pending_work_retains_one_fresh_status_per_axis(three_axes, operation):
    device, wire = three_axes.device, three_axes.wire
    setattr(device, operation, {4: object()})
    assert device.get_controller_status_local() == 0
    assert wire.commands == ["?SERNUM", "?ASTAT", "?CNT1", "?ASTAT", "?CNT2", "?ASTAT", "?CNT3"]


def test_nonready_slot_requires_separate_check(three_axes):
    device, wire = three_axes.device, three_axes.wire
    wire.vector = "ROR"
    assert device.get_controller_status_local() == 0
    assert device._delay_lines_parameters[2]["state"] == three_axes.states.INIT
    assert wire.commands == ["?SERNUM", "?ASTAT", "?CNT1", "?ASTAT", "?CNT2", "?CNT3"]


def test_mid_poll_loss_on_ready_axis_still_aborts_remaining_reads(three_axes):
    device, wire = three_axes.device, three_axes.wire
    original = wire.recv

    def recv(size):
        if wire.commands[-1] == "?CNT2":
            raise TimeoutError
        return original(size)

    wire.recv = recv
    assert "Connection with PS90 is lost" in device.get_controller_status_local()
    assert device.get_state() == three_axes.states.FAULT
    assert wire.commands == ["?SERNUM", "?ASTAT", "?CNT1", "?CNT2"]


def test_idle_report_is_single_use_and_bound_to_socket(three_axes):
    device = three_axes.device
    assert device.get_status_axis_local(1) == 0
    assert device.lib.ready_slots_for_poll() == (1, 2, 3)
    assert device.lib.ready_slots_for_poll() == ()
    assert device.get_status_axis_local(1) == 0
    device.lib._controller._socket = object()
    assert device.lib.ready_slots_for_poll() == ()
