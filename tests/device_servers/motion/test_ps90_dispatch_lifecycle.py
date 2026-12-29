"""Exercise public PS90 commands through the vendor wrapper with simulated TCP and DLL backends."""

from types import SimpleNamespace

import pytest


class SimulatedSocket:
    before = "100"
    after = "200"
    status = "R"
    serial = "25010013"
    fail_send = False

    def __init__(self):
        self.commands = []

    @property
    def writes(self):
        return [cmd for cmd in self.commands if not cmd.startswith("?")]

    def settimeout(self, value):
        self.timeout = value

    def sendall(self, data):
        command = data.decode("ascii").rstrip("\r")
        self.commands.append(command)
        if command == "PGO1" and self.fail_send:
            raise TimeoutError("PGO delivery unknown")

    def recv(self, _size):
        dispatched = "PGO1" in self.commands
        command = self.commands[-1]
        replies = {
            "?ASTAT": self.status if dispatched else "R",
            "?CNT1": self.after if dispatched else self.before,
            "?SERNUM": self.serial,
        }
        if command not in replies:
            pytest.fail(f"Unexpected read after {self.commands}")
        reply = replies[command]
        if reply is None:
            raise TimeoutError
        return (reply.rstrip("\r\n") + "\r").encode("ascii")


@pytest.fixture
def rig(monkeypatch):
    from DeviceServers.motion.owis import DS_OWIS_PS90 as ps90
    from DeviceServers.motion.owis import ps90_stream, ps90_tcp_adapter, ps90_vendor

    device = ps90.DS_OWIS_PS90()
    device.device_id = "1"
    device.friendly_name = "test"
    device._state = ps90.DevState.ON
    device._device_id_internal = device.control_unit_id = 1
    device._status_check_fault = 0
    device._delay_lines_parameters = {
        1: dict(position=0.5, pitch=1.0, state=ps90.DevState.ON, limit_min=0.0, limit_max=10.0)
    }
    device.follow = {}
    device.ovis_tcp_keep_motor_on = False
    device.info = device.error = lambda *_: None
    device._read_power_dependency_state = lambda: (True, "")
    device.lib = ps90_tcp_adapter._PS90TcpAdapter("simulator", command_delay=0)
    device.lib._microsteps[1] = 1  # 200 counts/mm
    controller = device.lib._controller
    wire = controller._socket = SimulatedSocket()
    controller._drain_socket = lambda: None
    controller.connect = lambda: pytest.fail("Unexpected reconnect")
    workers = []

    def schedule(*, target, args, daemon):
        return SimpleNamespace(start=lambda: workers.append(args))

    monkeypatch.setattr(ps90, "Thread", schedule)
    monkeypatch.setattr(ps90_vendor, "sleep", lambda _: None)
    clock = SimpleNamespace(now=0.0)
    clock.monotonic = lambda: clock.now
    clock.sleep = lambda t: setattr(clock, "now", clock.now + t)
    monkeypatch.setattr(ps90_tcp_adapter, "time", clock)
    monkeypatch.setattr(ps90_stream, "monotonic", clock.monotonic)
    return SimpleNamespace(device=device, wire=wire, workers=workers, states=ps90.DevState)


@pytest.mark.parametrize("keep_on", [False, True])
def test_verified_motion_preserves_follow_policy(rig, keep_on):
    rig.device.ovis_tcp_keep_motor_on = keep_on
    assert rig.device.move_axis([1, 1.0]) == "0"
    assert rig.wire.writes == ["PSET1=200", "PGO1"]
    assert rig.device.get_pos(1) == 1.0
    assert rig.workers == ([] if keep_on else [(1,)])
    assert list(rig.device.follow) == ([] if keep_on else [1])


@pytest.mark.parametrize("before", ["", "broken", "nan", None])
def test_invalid_baseline_prevents_dispatch(rig, before):
    rig.wire.before = before
    result = rig.device.move_axis([1, 1.0])
    assert rig.wire.writes == ["PSET1=200"]
    assert "PS90 motion not dispatched" in result
    assert not rig.workers and not rig.device.follow


@pytest.mark.parametrize("keep_on", [False, True])
@pytest.mark.parametrize("status, after, fail_send", [
    pytest.param("", "200", False, id="lost-status-at-target"),
    pytest.param("R", "", False, id="blank-count"),
    pytest.param("T", None, False, id="transition-without-count"),
    pytest.param("R", "bad", False, id="malformed-count"),
    pytest.param("R", "100", False, id="unchanged-until-deadline"),
    pytest.param("R", "200", True, id="send-timeout"),
])
def test_unconfirmed_motion_never_replays_reinitializes_or_powers_down(
    rig, keep_on, status, after, fail_send
):
    rig.device.ovis_tcp_keep_motor_on = keep_on
    rig.wire.status, rig.wire.after, rig.wire.fail_send = status, after, fail_send
    result = rig.device.move_axis([1, 1.0])
    assert rig.wire.writes == ["PSET1=200", "PGO1"]
    assert "PS90 motion unconfirmed" in result
    assert not rig.workers and not rig.device.follow
    assert rig.device.get_pos(1) == 0.5


@pytest.mark.parametrize("serial", ["", "  \r", None])
def test_serial_loss_allows_only_stop_among_axis_writes(rig, serial):
    device = rig.device
    rig.wire.serial = serial
    assert device.get_controller_status_local() == "Connection with PS90 is lost"
    assert device.get_state() == rig.states.FAULT
    assert device._status_check_fault == 1
    assert device.move_axis([1, 1.0]) != "0"
    assert device.define_position_axis([1, 1.0]) != "0"
    for command in (
        device.init_axis, device.turn_on_axis, device.turn_off_axis, device.set_param_axis
    ):
        assert command(1) != "0"
    assert device.stop_axis(1) == "0"
    assert rig.wire.commands == ["?SERNUM", "STOP1"]
    assert device.get_state() == rig.states.FAULT


def test_serial_loss_after_move_claim_prevents_all_dispatch_io(rig):
    device = rig.device
    submit = device.move_axis_local

    def lose_status(args):
        rig.wire.serial = ""
        assert device.get_controller_status_local() == "Connection with PS90 is lost"
        assert device.get_state() == rig.states.FAULT
        return submit(args)

    device.move_axis_local = lose_status
    result = device.move_axis([1, 1.0])
    assert rig.wire.commands == ["?SERNUM"]
    assert result != "0"
    assert not rig.workers and not device.follow


def test_stop_in_fault_never_reconnects_a_disconnected_transport(rig):
    rig.device.set_state(rig.states.FAULT)
    rig.device.lib._controller._socket = None
    assert rig.device.stop_axis(1) != "0"
    assert not rig.wire.commands
    assert rig.device.get_state() == rig.states.FAULT


@pytest.mark.parametrize("before_dispatch", [True, False])
def test_stop_between_exchanges_cannot_be_undone_by_inflight_move(rig, before_dispatch):
    controller = rig.device.lib._controller
    query = controller.query
    stops = []

    def interrupt(command, **options):
        reply = query(command, **options)
        # Issue a real stop after the exchange lock is released, before the
        # adapter consumes its preflight count or first confirmation status.
        dispatched = "PGO1" in rig.wire.commands
        if not stops and (
            (before_dispatch and command == "?CNT1" and not dispatched)
            or (not before_dispatch and command == "?ASTAT" and dispatched)
        ):
            stops.append(rig.device.stop_axis(1))
        return reply

    controller.query = interrupt
    result = rig.device.move_axis([1, 1.0])
    assert stops == ["0"]
    if before_dispatch:
        assert rig.wire.writes == ["PSET1=200", "STOP1"]
        assert result != "0"
    else:
        assert rig.wire.writes == ["PSET1=200", "PGO1", "STOP1"]
    assert not rig.workers and not rig.device.follow


@pytest.fixture
def native(rig):
    calls = rig.calls = []
    replies = iter((-4, 0))

    def ready(axis, force_reinit=False):
        calls.append("reinit" if force_reinit else "ready")
        return 0

    def go(unit, axis):
        calls.append("go")
        return next(replies)

    rig.device._ensure_axis_ready_for_motion = ready
    rig.device.lib = SimpleNamespace(
        PS90_SetTargetEx=lambda unit, axis, target: calls.append("set") or 0,
        PS90_GoTarget=go,
        PS90_Stop=lambda unit, axis: calls.append("stop") or 0,
        PS90_GetPosition=lambda unit, axis: 10000,
        PS90_GetReadError=lambda unit: 0,
    )
    return rig


def test_native_wrong_state_still_permits_one_retry(native):
    assert native.device.move_axis([1, 1.0]) == "0"
    assert native.calls == ["ready", "set", "go", "reinit", "set", "go"]
    assert native.workers == [(1,)]


def test_stop_during_native_vendor_delay_prevents_go(native, monkeypatch):
    from DeviceServers.motion.owis import ps90_vendor

    def interrupt(_):
        if native.calls == ["ready", "set"]:
            assert native.device.stop_axis(1) == "0"

    monkeypatch.setattr(ps90_vendor, "sleep", interrupt)
    result = native.device.move_axis([1, 1.0])
    assert native.calls == ["ready", "set", "stop"]
    assert result != "0"
    assert not native.workers and not native.device.follow
