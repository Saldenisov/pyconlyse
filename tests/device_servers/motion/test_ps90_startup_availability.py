"""Scheduled startup with contending Tango clients and a simulated serial bridge."""

from contextlib import contextmanager
from threading import Event

import pytest

from tests.device_servers.motion.test_ps90_startup_sequence import axis_sequence, startup


@pytest.fixture
def scheduled(startup, monkeypatch):  # noqa: F811 - reuse the imported pytest fixture
    import tango
    from DeviceServers.base.power_dependency import PowerDependencyState

    device, wire = startup.device, startup.wire
    device.power_dependency_device = "simulated/pdu/1"
    device.power_dependency_output_id = 1
    device.power_dependency_auto_turn_on = 1
    device.power_dependency_poll_interval_s = 12
    device.serial_number = 123
    wire.registers["SERNUM"] = "123"
    startup.power = True
    device._read_power_dependency_state = lambda: PowerDependencyState(True, startup.power, "PDU")
    device.find_device()
    device._power_probe_pending = True
    device._power_probe_due_at = 0.0
    device._status_check_fault = 0
    device.archive_state = {}
    device.previous_archive_state = {}
    for params in device._delay_lines_parameters.values():
        params["position"] = 0.0
    device.register_variables_for_archive()
    device.warn = lambda message, *_: pytest.fail(message)
    held = []
    startup.monitor_times = []
    startup.stop = Event()
    startup.gaps = []
    startup.on_gap = lambda: None
    startup.transitions = []
    set_state = device.set_state

    def transition(state):
        startup.transitions.append((state, len(wire.commands)))
        set_state(state)

    device.set_state = transition

    @contextmanager
    def monitor(target):
        assert target is device and not held
        held.append("monitor")
        start = startup.clock.elapsed
        try:
            yield
        finally:
            assert held.pop() == "monitor"
            startup.monitor_times.append(startup.clock.elapsed - start)

    @contextmanager
    def lifecycle():
        assert held and held[0] == "monitor"
        held.append("lock")
        try:
            yield
        finally:
            assert held.pop() == "lock"

    def wait(seconds):
        assert not held
        if seconds == 12:
            return bool(startup.monitor_times)
        assert len(startup.gaps) < 200
        startup.clock.sleep(seconds)
        with monitor(device):
            startup.gaps.append((device.get_state(), device.initialization_state()))
            startup.on_gap()
        return startup.stop.is_set()

    device._get_lifecycle_lock = lifecycle
    monkeypatch.setattr(tango, "AutoTangoMonitor", monitor, raising=False)
    monkeypatch.setattr(startup.stop, "wait", wait)
    startup.run = lambda: device._power_dependency_monitor_loop(startup.stop)
    return startup


@pytest.mark.parametrize("reply_delay, poll_interval", [(0.18, 0.05), (0.8, 1.0)])
def test_scheduled_setup_releases_both_locks_and_rejects_competing_commands(
    scheduled, reply_delay, poll_interval
):
    device, wire = scheduled.device, scheduled.wire
    wire.reply_delay = reply_delay
    device.ovis_tcp_init_poll_interval = poll_interval
    power_reads = []
    read_supply = device._read_power_dependency_state

    def read_power():
        power_reads.append(len(wire.commands))
        return read_supply()

    device._read_power_dependency_state = read_power

    def contend():
        before = list(wire.commands)
        device.get_controller_status()
        assert "skipped" in device.recover()
        device.turn_on()
        assert not device.is_ensure_on_allowed()
        device.ensure_on()
        assert device.move_axis([1, 1]) != "0"
        with pytest.raises(RuntimeError, match="write failed"):
            device.write_pos1(1)
        with pytest.raises(RuntimeError, match="denied"):
            device.read_position_axis(1)
        assert wire.commands == before

    scheduled.on_gap = contend
    scheduled.run()
    assert wire.commands == ["?SERNUM", *axis_sequence(1), *axis_sequence(2), *axis_sequence(3)]
    assert scheduled.clock.elapsed > 5.69
    assert max(scheduled.monitor_times) < reply_delay + 0.1
    assert len(scheduled.gaps) >= 24
    assert [n for n in power_reads if n] == [1, 10, 20, 29, 39, 48, 58]
    assert set(scheduled.gaps) == {(scheduled.states.STANDBY, "IN_PROGRESS")}
    assert [n for s, n in scheduled.transitions if s == scheduled.states.ON] == [len(wire.commands)]
    assert device.hardware_connection_state() == "READY"
    assert device.initialization_state() == "SUCCEEDED"
    assert device.is_ensure_on_allowed()
    assert device.previous_archive_state == {
        "State": scheduled.states.ON,
        "position_axis_1": 0.0,
        "position_axis_2": 0.0,
        "position_axis_3": 0.0,
    }


@pytest.mark.parametrize("confirmed", [True, False])
def test_stop_during_readiness_wait_cancels_setup_even_if_unconfirmed(scheduled, confirmed):
    device, wire = scheduled.device, scheduled.wire
    wire.status = "III"
    if not confirmed:
        send = wire.sendall

        def drop_stop(data):
            if data == b"STOP1\r":
                raise OSError("STOP failed")
            return send(data)

        wire.sendall = drop_stop

    def stop():
        if "?ASTAT" in wire.commands:
            assert (device.stop_axis(1) == "0") is confirmed

    scheduled.on_gap = stop
    scheduled.run()
    assert wire.commands == ["?SERNUM", *axis_sequence(1)[:9]] + (["STOP1"] if confirmed else [])
    assert device.get_state() == (scheduled.states.STANDBY if confirmed else scheduled.states.FAULT)
    assert device.initialization_state() == "FAILED"
    assert device._automatic_setup is None


@pytest.mark.parametrize("after, count", [("AMPSHNT1=0", 1), ("?DRICUR3", 2)])
def test_turn_off_cancels_setup_and_disconnects(scheduled, after, count):
    device, wire = scheduled.device, scheduled.wire

    def turn_off():
        if wire.commands[-1] == after and wire.commands.count(after) == count:
            device.turn_off()

    scheduled.on_gap = turn_off
    scheduled.run()
    assert wire.commands[-1] == after
    assert wire.closed
    assert device._automatic_setup is None
    assert not device._power_probe_pending
    assert device.get_state() == scheduled.states.OFF
    assert device.hardware_connection_state() == "DISCONNECTED"
    assert all(state != scheduled.states.ON for state, _ in scheduled.transitions)


def test_missing_axis_configuration_never_publishes_ready(scheduled):
    scheduled.device._delay_lines_parameters.clear()
    scheduled.run()
    assert scheduled.wire.commands == ["?SERNUM"]
    assert scheduled.device.get_state() == scheduled.states.FAULT
    assert scheduled.device.initialization_state() == "FAILED"
    assert "no valid axis" in scheduled.device.turn_on_local()
    assert scheduled.device.get_state() == scheduled.states.FAULT


@pytest.mark.parametrize("power", [False, None, "exception"])
def test_loss_of_confirmed_power_prevents_remaining_setup(scheduled, power):
    def broken_pdu():
        raise TimeoutError("no PDU reply")

    def lose_power():
        if len(scheduled.gaps) == 2:
            if power == "exception":
                scheduled.device._read_power_dependency_state = broken_pdu
            else:
                scheduled.power = power

    scheduled.on_gap = lose_power
    scheduled.run()
    assert scheduled.wire.commands == ["?SERNUM", *axis_sequence(1)[:9]]
    assert scheduled.device.get_state() == (
        scheduled.states.OFF if power is False else scheduled.states.FAULT
    )
    assert scheduled.device._automatic_setup is None
    assert scheduled.device.initialization_state() != "SUCCEEDED"


def test_stale_power_read_cannot_overwrite_a_newer_transition(scheduled):
    import tango
    from DeviceServers.base.power_dependency import PowerDependencyState

    def stale_read():
        with tango.AutoTangoMonitor(scheduled.device):
            scheduled.device._apply_power_dependency_state(PowerDependencyState(True, False, "off"))
        return PowerDependencyState(True, True, "stale")

    def during_gap():
        if len(scheduled.gaps) == 2:
            scheduled.device._read_power_dependency_state = stale_read

    scheduled.on_gap = during_gap
    scheduled.run()
    assert scheduled.wire.commands == ["?SERNUM", *axis_sequence(1)[:9]]
    assert scheduled.device.get_state() == scheduled.states.OFF
    assert scheduled.device._automatic_setup is None


def test_lost_profile_reply_aborts_without_retry_or_false_connection(scheduled):
    scheduled.wire.drop = "?HOLCUR2"
    scheduled.run()
    assert scheduled.wire.commands == ["?SERNUM", *axis_sequence(1), *axis_sequence(2)[:5]]
    assert scheduled.device.get_state() == scheduled.states.FAULT
    assert scheduled.device.hardware_connection_state() == "DISCONNECTED"
    assert scheduled.device.initialization_state() == "FAILED"
    assert scheduled.device._automatic_setup is None


@pytest.mark.parametrize("retire", ["shutdown", "reinit"])
def test_retired_worker_cannot_touch_replacement_session(scheduled, retire):
    replacement = object()

    def cancel():
        if scheduled.wire.commands[-1] == "?ASTAT":
            if retire == "shutdown":
                scheduled.stop.set()
            else:
                scheduled.device._automatic_setup = replacement
                scheduled.device.lib = object()

    scheduled.on_gap = cancel
    scheduled.run()
    assert scheduled.wire.commands == ["?SERNUM", *axis_sequence(1)[:9]]
    assert scheduled.device.get_state() == scheduled.states.STANDBY
    if retire == "reinit":
        assert scheduled.device._automatic_setup is replacement


def test_failure_never_publishes_on_even_if_serial_poll_succeeds(scheduled):
    device = scheduled.device
    scheduled.wire.status = "III"
    scheduled.run()
    assert device.get_state() == scheduled.states.FAULT
    assert device.initialization_state() == "FAILED"
    assert all(state != scheduled.states.ON for state, _ in scheduled.transitions)
    assert scheduled.wire.commands.count("?ASTAT") == 110
    assert max(scheduled.monitor_times) < 0.5
    for axis in (1, 2, 3):
        scheduled.wire.registers[f"CNT{axis}"] = "0"
    scheduled.wire.status = "RRR"
    import tango
    with tango.AutoTangoMonitor(device):
        device.get_controller_status()
    assert scheduled.wire.commands.count("?SERNUM") == 2
    assert device.get_state() == scheduled.states.FAULT
