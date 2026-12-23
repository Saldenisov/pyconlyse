"""PS90 timer tests with deterministic ticks, simulated I/O and Tango stubs."""

from types import SimpleNamespace

import pytest


@pytest.fixture
def rig(monkeypatch):
    from DeviceServers.motion.owis import DS_OWIS_PS90 as ps90

    device = ps90.DS_OWIS_PS90()
    device.device_id = "1"
    device.friendly_name = "test"
    device._state = ps90.DevState.ON
    device._device_id_internal = device.control_unit_id = 1
    device._status_check_fault = 0
    device._delay_lines_parameters = {
        axis: dict(position=0.0, state=ps90.DevState.ON, limit_min=0.0, limit_max=10.0)
        for axis in (1, 2)
    }
    device.follow = {}
    trial = SimpleNamespace(
        module=ps90, device=device, tick=0, workers=[], off=[], reads=[], messages=[]
    )

    def read(_unit, axis):
        trial.reads.append(axis)
        return 2.0, ""

    def schedule(*, target, args, daemon):
        def run():
            monkeypatch.setattr(ps90, "current_thread", lambda: thread, raising=False)
            target(*args)

        thread = SimpleNamespace(start=lambda: trial.workers.append(run))
        return thread

    def tick(wait):
        assert wait == 1.0
        trial.tick += 1
        trial.poll()

    trial.poll = lambda: device.read_position_axis_local(1)
    monkeypatch.setattr(ps90, "Thread", schedule)
    monkeypatch.setattr(ps90, "sleep", tick)
    device.info = lambda message, *_: trial.messages.append(message)
    device.error = lambda message, *_: trial.messages.append(message)
    device._get_axis_state_ps90 = lambda *_: (3, "")
    device._set_target_ex_ps90 = lambda *_: (True, "")
    device._go_target_ps90 = lambda *_, **_options: (True, "")
    device._get_pos_ex_ps90 = read
    device._motor_off_ps90 = lambda _, axis: trial.off.append((axis, trial.tick)) or (True, "")
    return trial


def test_frozen_polling_times_out_without_motor_command(rig):
    assert rig.device.move_axis([1, 2.0]) == "0"
    rig.poll = lambda: None
    rig.workers[0]()
    assert rig.off == []
    assert rig.reads == [1]
    assert rig.tick == 180
    assert "leaving motor state unchanged" in rig.messages[-1]
    assert not rig.device.follow


def test_five_fresh_comparisons_reuse_existing_polls(rig):
    device = rig.device
    device._get_serial_number_ps90 = lambda _: 123
    rig.poll = device.get_controller_status_local
    assert device.move_axis([1, 2.0]) == "0"
    rig.workers[0]()
    assert rig.off == [(1, 5)]
    assert rig.reads == [1] + [1, 2] * 5
    assert not device.follow


@pytest.mark.parametrize("break_at_five", [
    "gap", "invalid", "nan", "exception", "bad_status", "excursion", "stop_pending",
])
def test_interrupted_sequence_needs_new_baseline_and_five_comparisons(rig, break_at_five):
    device = rig.device

    def poll():
        if rig.tick == 5:
            if break_at_five == "gap":
                # Axis 2 and a cached value on axis 1 cannot refresh axis 1.
                device.get_pos(1)
                device.read_position_axis_local(2)
                return
            if break_at_five == "bad_status":
                device._get_axis_state_ps90 = lambda *_: (False, "read error")
                assert device.get_status_axis_local(1) != 0
                device._get_axis_state_ps90 = lambda *_: (3, "")
                assert device.get_status_axis_local(1) == 0
            elif break_at_five == "stop_pending":
                device._axis_stop_in_progress = {1: 1}
            else:
                read = device._get_pos_ex_ps90

                def interrupted(*_):
                    if break_at_five == "exception":
                        raise TimeoutError
                    if break_at_five == "invalid":
                        return False, "communication error"
                    if break_at_five == "nan":
                        return float("nan"), ""
                    return 2.001, ""

                device._get_pos_ex_ps90 = interrupted
                if break_at_five == "exception":
                    with pytest.raises(TimeoutError):
                        device.read_position_axis_local(1)
                else:
                    device.read_position_axis_local(1)
                device._get_pos_ex_ps90 = read
        elif rig.tick == 6:
            device._axis_stop_in_progress = {}
        # A concurrent viewer can return another good sample before the tick.
        device.read_position_axis_local(1)

    rig.poll = poll
    assert device.move_axis([1, 2.0]) == "0"
    rig.workers[0]()
    expected = 11 if break_at_five in ("gap", "stop_pending") else 10
    assert rig.off == [(1, expected)]


def test_multiple_reads_per_tick_cannot_accelerate_shutoff(rig):
    device = rig.device

    def poll():
        for _ in range(12):
            assert device.read_position_axis(1) == 2.0

    rig.poll = poll
    assert device.move_axis([1, 2.0]) == "0"
    rig.workers[0]()
    assert rig.off == [(1, 5)]


@pytest.mark.parametrize("profile", ["axis", "tcp", "changed"])
def test_keep_on_prevents_power_off(rig, profile):
    device = rig.device
    params = device._delay_lines_parameters[1]
    if profile == "tcp":
        device.lib = rig.module._PS90TcpAdapter("simulator")
        device.lib._controller._socket = object()
        device.ovis_tcp_keep_motor_on = True
    else:
        params["keep_on"] = profile == "axis"
    assert device.move_axis([1, 2.0]) == "0"
    if profile == "changed":
        params["keep_on"] = True
        rig.workers[0]()
    else:
        assert not rig.workers
    assert rig.reads == [1] * (6 if profile == "changed" else 1)
    assert not device.follow
    assert not rig.off


@pytest.mark.parametrize("when", ["before_start", "last_tick", "timeout"])
def test_superseded_worker_cannot_switch_off_or_remove_current_move(rig, when):
    device = rig.device
    assert device.move_axis([1, 2.0]) == "0"
    if when == "before_start":
        assert device.move_axis([1, 3.0]) == "0"
    else:
        def poll():
            if when == "last_tick":
                device.read_position_axis_local(1)
            if rig.tick == (5 if when == "last_tick" else 180):
                assert device.move_axis([1, 3.0]) == "0"

        rig.poll = poll
    rig.workers[0]()
    assert not rig.off
    assert 1 in device.follow
    previous_tick = rig.tick
    rig.poll = lambda: device.read_position_axis_local(1)
    rig.workers[1]()
    assert rig.off == [(1, previous_tick + 5)]
    assert not device.follow


@pytest.mark.parametrize("event", [
    "lost", "recovered", "power_off", "turn_off", "delete", "axis_removed", "reopened_socket",
])
def test_old_session_cannot_switch_off_after_reconnect(rig, event):
    device = rig.device
    if event == "reopened_socket":
        device.lib = rig.module._PS90TcpAdapter("simulator")
        device.lib._controller._socket = object()
        device.ovis_tcp_keep_motor_on = False

    def poll():
        assert device.read_position_axis_local(1) == 0
        if rig.tick != 5:
            return
        if event in ("lost", "recovered"):
            device._get_serial_number_ps90 = lambda _: -1
            if event == "recovered":
                device._status_check_fault = device.recovery_fault_threshold
                device._attempt_recover_connection = lambda: True
            result = device.get_controller_status_local()
            assert (result == 0) == (event == "recovered")
        elif event == "power_off":
            device._handle_power_dependency_off("test supply")
        elif event == "turn_off":
            device._disconnect_ps90 = lambda _: (True, "")
            assert device.turn_off_local() == 0
        elif event == "delete":
            device.delete_device()
        elif event == "axis_removed":
            device._delay_lines_parameters.pop(1)
        elif event == "reopened_socket":
            device.lib._controller._socket = object()
        # The reconnected controller can have exactly the same unit ID.
        device._device_id_internal = 1
        device.set_state(rig.module.DevState.ON)

    assert device.move_axis([1, 2.0]) == "0"
    rig.poll = poll
    rig.workers[0]()
    assert not device.follow
    assert not rig.off


def test_delete_during_go_target_cannot_arm_worker(rig):
    device = rig.device

    def start(*_, **_options):
        device.delete_device()
        return True, ""

    device._go_target_ps90 = start
    assert device.move_axis([1, 2.0]) == "0"
    assert not rig.workers
    assert not device.follow
    assert not rig.off


@pytest.fixture
def tcp(rig, monkeypatch):
    from DeviceServers.motion.owis import ps90_vendor

    device = rig.device
    adapter = rig.module._PS90TcpAdapter("simulator")
    device.lib = adapter
    adapter._controller._socket = object()
    adapter._microsteps[1] = 1
    device.ovis_tcp_keep_motor_on = False
    device._delay_lines_parameters[1].update(pitch=1.0, position=42.0)
    del device._get_pos_ex_ps90, device._get_axis_state_ps90
    monkeypatch.setattr(ps90_vendor, "sleep", lambda _: None)
    rig.count = "0"
    rig.astat = "R"
    rig.commands = []

    def query(command):
        rig.commands.append(command)
        if command == "?ASTAT":
            return rig.astat
        if command == "?AXIS1":
            return "3"
        assert command == "?CNT1"
        if isinstance(rig.count, Exception):
            raise rig.count
        return rig.count

    adapter._controller.query = query

    def poll():
        device.get_status_axis_local(1)
        device.read_position_axis_local(1)

    rig.poll = poll
    return rig


@pytest.mark.parametrize("reply", ["", "  ", "OK", "broken", "nan", "-inf", TimeoutError()])
def test_missing_or_malformed_count_is_not_a_zero_position(tcp, reply):
    tcp.count = reply
    assert tcp.device.move_axis([1, 0.0]) == "0"
    tcp.workers[0]()
    assert tcp.device.get_pos(1) == 42.0
    assert not tcp.off
    assert tcp.tick == 180
    assert tcp.commands == ["?ASTAT", "?CNT1"] * 181


@pytest.mark.parametrize("reply, expected", [
    ("0", 0.0), ("-0", 0.0), (" +0.0 ", 0.0), ("-200", -1.0), ("+2.5e2", 1.25)
])
def test_valid_tcp_count_and_ready_status(tcp, reply, expected):
    tcp.count = reply
    assert tcp.device.move_axis([1, 0.0]) == "0"
    tcp.workers[0]()
    assert tcp.device.get_pos(1) == expected
    assert tcp.off == [(1, 5)]
    assert tcp.commands == ["?ASTAT", "?CNT1"] * 6


@pytest.mark.parametrize("status", ["M", "T", "?", "", None])
def test_active_or_unconfirmed_tcp_status_is_not_ready(tcp, status):
    assert tcp.device.move_axis([1, 0.0]) == "0"
    if status is None:
        tcp.poll = lambda: tcp.device.read_position_axis_local(1)
    else:
        tcp.astat = status
    tcp.workers[0]()
    assert tcp.device.get_pos(1) == 0.0
    assert not tcp.off
    assert tcp.tick == 180


def test_pending_read_blocks_power_off_without_blocking_a_new_move(rig):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    device = rig.device
    started, release = Event(), Event()
    read = device._get_pos_ex_ps90

    def delayed_read(*args):
        started.set()
        assert release.wait(5)
        return read(*args)

    with ThreadPoolExecutor(max_workers=1) as executor:
        def poll():
            device.read_position_axis_local(1)
            if rig.tick == 5:
                device._get_pos_ex_ps90 = delayed_read
                rig.pending = executor.submit(device.read_position_axis_local, 1)
                assert started.wait(5)
                device._get_pos_ex_ps90 = read
            elif rig.tick == 6:
                assert device.move_axis([1, 3.0]) == "0"

        rig.poll = poll
        assert device.move_axis([1, 2.0]) == "0"
        try:
            rig.workers[0]()
            assert not rig.off
            assert len(rig.workers) == 2
        finally:
            release.set()
        assert rig.pending.result(timeout=5) == 0
    # Late read must not supply a second sample to the new move.
    rig.poll = lambda: None if rig.tick == 7 else device.read_position_axis_local(1)
    rig.workers[1]()
    assert rig.off == [(1, 12)]


def test_new_operation_claim_precedes_its_first_hardware_call(rig):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    device = rig.device
    claimed, release = Event(), Event()
    submit = device.move_axis_local

    def delayed_submit(args):
        claimed.set()
        assert release.wait(5)
        return submit(args)

    with ThreadPoolExecutor(max_workers=1) as executor:
        def poll():
            device.read_position_axis_local(1)
            if rig.tick == 5:
                device.move_axis_local = delayed_submit
                rig.next_move = executor.submit(device.move_axis, [1, 3.0])
                assert claimed.wait(5)

        rig.poll = poll
        assert device.move_axis([1, 2.0]) == "0"
        try:
            rig.workers[0]()
            assert not rig.off
        finally:
            release.set()
        assert rig.next_move.result(timeout=5) == "0"
    rig.poll = lambda: device.read_position_axis_local(1)
    rig.workers[1]()
    assert rig.off == [(1, 10)]


def test_non_tango_position_default_is_unchanged(tcp):
    tcp.count = "OK"
    assert tcp.device.lib._controller.get_position(1) == 0.0
    assert tcp.commands == ["?CNT1"]


@pytest.mark.parametrize("command", ["turn_on_axis", "turn_off_axis", "init_axis"])
def test_explicit_axis_action_supersedes_timer(rig, monkeypatch, command):
    device = rig.device
    device._motor_on_ps90 = device._motor_init_ps90 = lambda *_: (True, "")
    device._set_target_mode_ps90 = lambda *_: (True, "")
    device.set_param_axis = lambda _: "0"
    assert device.move_axis([1, 2.0]) == "0"
    monkeypatch.setattr(rig.module, "sleep", lambda _: None)
    assert getattr(device, command)(1) == "0"
    assert not device.follow
    device._delay_lines_parameters[1]["state"] = rig.module.DevState.ON
    rig.workers[0]()
    # init_axis already powers down after setup when keep_on is false.
    assert rig.off == ([] if command == "turn_on_axis" else [(1, 0)])


@pytest.mark.parametrize("failure", ["construct", "start"])
def test_timer_failure_does_not_reject_an_accepted_move(rig, monkeypatch, failure):
    def fail():
        raise RuntimeError("thread unavailable")

    def thread(**kwargs):
        if failure == "construct":
            fail()
        return SimpleNamespace(start=fail)

    monkeypatch.setattr(rig.module, "Thread", thread)
    assert rig.device.move_axis([1, 2.0]) == "0"
    assert not rig.device.follow
    assert not rig.off
    assert any("thread unavailable" in message for message in rig.messages)


@pytest.mark.parametrize("event", ["stop", "failed_stop", "redefine"])
def test_axis_command_invalidates_pre_command_samples(rig, event):
    device = rig.device

    def poll():
        device.read_position_axis_local(1)
        if rig.tick == 5:
            if event == "redefine":
                device._set_position_ex_ps90 = lambda *_: (True, "")
                assert device.define_position_axis([1, 2.0]) == "0"
            else:
                device._stop_axis_ps90 = lambda *_: (event == "stop", "test")
                assert (device.stop_axis(1) == "0") == (event == "stop")

    assert device.move_axis([1, 2.0]) == "0"
    rig.poll = poll
    rig.workers[0]()
    assert rig.off == [(1, 11)]


def test_tcp_position_seen_during_motion_cannot_seed_ready_window(tcp):
    poll = tcp.poll

    def interrupt():
        if tcp.tick == 5:
            tcp.astat = "T"
            poll()
            tcp.astat = "R"
        poll()

    assert tcp.device.move_axis([1, 0.0]) == "0"
    tcp.poll = interrupt
    tcp.workers[0]()
    assert tcp.off == [(1, 10)]


def test_tcp_readiness_can_be_paired_with_a_different_position_reader(tcp):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as pool:
        def poll():
            assert tcp.device.get_status_axis_local(1) == 0
            assert pool.submit(tcp.device.read_position_axis_local, 1).result(timeout=5) == 0

        tcp.poll = poll
        assert tcp.device.move_axis([1, 0.0]) == "0"
        tcp.workers[0]()
    assert tcp.off == [(1, 5)]
    assert tcp.commands == ["?ASTAT", "?CNT1"] * 6
