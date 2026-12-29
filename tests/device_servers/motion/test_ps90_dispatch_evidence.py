"""Offline PS90 health and dispatch evidence, without issuing any real command."""

from types import SimpleNamespace

import pytest


@pytest.fixture
def replay(monkeypatch):
    from DeviceServers.motion.owis import ps90_stream, ps90_tcp_adapter, ps90_vendor

    device = ps90_vendor.PS90VendorCalls()
    device.lib = ps90_tcp_adapter._PS90TcpAdapter("simulator", command_delay=0)
    device.lib._microsteps[1] = 1  # 200 counts/mm
    commands = []
    replies = []

    class Socket:
        def settimeout(self, value):
            self.timeout = value

        def sendall(self, data):
            commands.append(data.decode("ascii").rstrip("\r"))

        def recv(self, _size):
            if not replies:
                pytest.fail(f"Unexpected read after {commands}")
            reply = replies.pop(0)
            if reply is None:
                raise TimeoutError
            return (reply.rstrip("\r\n") + "\r").encode("ascii")

    device.lib._controller._socket = Socket()
    device.lib._controller._drain_socket = lambda: None
    monkeypatch.setattr(ps90_vendor, "sleep", lambda _: None)
    # Advance beyond the deadline after one observation. Never sleep on hardware.
    clock = SimpleNamespace(now=0.0)
    clock.monotonic = lambda: clock.now
    clock.sleep = lambda _: setattr(clock, "now", 2.0)
    monkeypatch.setattr(ps90_tcp_adapter, "time", clock)
    monkeypatch.setattr(ps90_stream, "monotonic", clock.monotonic)
    return device, commands, replies


@pytest.mark.parametrize("reply, expected", [
    (" 25010013\r", 25010013), ("0", 0), ("0012", 12), ("garbage", -1),
    ("  ", -1), ("1_2", -1), ("01234567890123456789012345", -1),
    pytest.param("", -1, id="empty"),
    pytest.param(None, -1, id="timeout"),
])
def test_serial_reply_must_identify_the_controller(replay, reply, expected):
    device, commands, replies = replay
    replies.append(reply)
    actual = device._get_serial_number_ps90(1)
    assert commands == ["?SERNUM"]
    assert actual == expected
    assert (device.lib.PS90_GetReadError(1) != 0) == (expected == -1)


@pytest.mark.parametrize("target, before, state, after, accepted", [
    pytest.param(1, "100", "T", "100", True, id="transition"),
    pytest.param(1, "100", "R", "105", True, id="displacement"),
    pytest.param(1, "100", "MRU", "102", True, id="minimum-displacement"),
    pytest.param(0, "0", "R", "-0", True, id="genuine-zero-target"),
    pytest.param(1, "198", "RIOUL", "198", True, id="within-two-counts"),
    pytest.param(1, "100", "R", "100", False, id="no-motion"),
    pytest.param(1, "100", "R", "bad", False, id="malformed-after"),
    pytest.param(0, "0", "R", None, False, id="timeout-at-zero"),
    pytest.param(1, "100", "R", "inf", False, id="nonfinite-after"),
    pytest.param(1, "100", "T", "", False, id="transition-without-count"),
])
def test_dispatch_requires_movement_or_a_verified_target(
    replay, target, before, state, after, accepted
):
    device, commands, replies = replay
    replies.extend((before, state, after))
    assert device._set_target_ex_ps90(1, 1, target) == (True, "")
    success, detail = device._go_target_ps90(1, 1)
    assert commands == [f"PSET1={target * 200}", "?CNT1", "PGO1", "?ASTAT", "?CNT1"]
    assert success is accepted
    if accepted:
        assert detail == ""
    else:
        assert detail.startswith("PS90 motion unconfirmed")
        assert "wrong state" not in detail.lower()


@pytest.mark.parametrize("before", [
    pytest.param("", id="empty-before"),
    pytest.param("bad", id="malformed-before"),
    None, "NaN", "-inf", "1_2",
])
def test_invalid_baseline_prevents_pgo(replay, before):
    device, commands, replies = replay
    replies.extend((before, "R", "100"))
    assert device._set_target_ex_ps90(1, 1, 1) == (True, "")
    success, detail = device._go_target_ps90(1, 1)
    assert not success and detail.startswith("PS90 motion not dispatched")
    assert commands == ["PSET1=200", "?CNT1"]


@pytest.mark.parametrize("state", [None, "", "TIMEOUT", "?", "O", "U"])
def test_missing_or_inactive_status_cannot_confirm_dispatch(replay, state):
    device, commands, replies = replay
    replies.extend(("100", state, "200"))
    success, detail = device._go_target_ps90(1, 1)
    assert not success and detail.startswith("PS90 motion unconfirmed")
    assert commands == ["?CNT1", "PGO1", "?ASTAT"]


@pytest.mark.parametrize("phase", ["send", "drain"])
def test_exception_after_possible_pgo_send_is_ambiguous(replay, phase):
    device, commands, replies = replay
    controller = device.lib._controller
    replies.append("100")
    send = controller._socket.sendall

    def sendall(data):
        send(data)
        if data == b"PGO1\r" and phase == "send":
            raise TimeoutError

    def drain():
        if commands and commands[-1] == "PGO1" and phase == "drain":
            raise ConnectionResetError

    controller._socket.sendall = sendall
    controller._drain_socket = drain
    success, detail = device._go_target_ps90(1, 1, before_dispatch=lambda: True)
    assert not success and detail.startswith("PS90 motion unconfirmed")
    assert commands == ["?CNT1", "PGO1"]


def test_disconnected_stop_cannot_open_another_session(replay):
    device, commands, _ = replay
    controller = device.lib._controller
    controller._socket = None
    controller.connect = lambda: pytest.fail("unexpected reconnect")
    assert device._stop_axis_ps90(1, 1) == (False, "communication error")
    assert commands == []


@pytest.mark.parametrize("code, expected", [
    (-4, "axis is in wrong state"), (-3, "syntax error"), (0, ""),
])
def test_native_dll_retains_original_error_meaning(replay, code, expected):
    device, _, _ = replay
    device.lib = SimpleNamespace(PS90_GoTarget=lambda unit, axis: code)
    assert device._go_target_ps90(1, 1) == (code == 0, expected)


def test_stop_winning_the_exchange_lock_prevents_pgo(replay):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    device, commands, replies = replay
    controller = device.lib._controller
    lock = controller.exchange_lock
    waiting, stopped = Event(), Event()
    checks = []

    class Gate:
        acquisitions = 0

        def __enter__(self):
            self.acquisitions += 1
            if self.acquisitions == 2:
                # The baseline has returned. PGO has not acquired the wire.
                waiting.set()
                if not stopped.wait(5):
                    pytest.fail("Stop did not complete before PGO")
            lock.acquire()

        def __exit__(self, *_):
            lock.release()

    def permit():
        checks.append((lock.locked(), stopped.is_set()))
        return not stopped.is_set()

    controller.exchange_lock = Gate()
    replies.append("100")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(device._go_target_ps90, 1, 1, before_dispatch=permit)
        try:
            assert waiting.wait(5)
            assert device._stop_axis_ps90(1, 1)[0]
        finally:
            stopped.set()
        success, detail = future.result(timeout=5)
    assert not success and detail.startswith("PS90 motion not dispatched")
    assert checks == [(True, True)]
    assert commands == ["?CNT1", "STOP1"]


@pytest.mark.parametrize("native", [False, True])
def test_guard_exception_prevents_dispatch(replay, native):
    device, commands, replies = replay
    if native:
        device.lib = SimpleNamespace(PS90_GoTarget=lambda *_: pytest.fail("unexpected PGO"))
    replies.append("100")

    def failed_check():
        raise RuntimeError("guard failed")

    success, detail = device._go_target_ps90(1, 1, before_dispatch=failed_check)
    assert not success and detail.startswith("PS90 motion not dispatched")
    assert commands == ([] if native else ["?CNT1"])


def test_late_transport_change_cannot_dispatch_on_replacement(replay, monkeypatch):
    from DeviceServers.motion.owis import ps90_vendor

    device, commands, _ = replay
    replacement = SimpleNamespace(PS90_GoTarget=lambda *_: pytest.fail("unexpected PGO"))
    monkeypatch.setattr(ps90_vendor, "sleep", lambda _: setattr(device, "lib", replacement))
    success, detail = device._go_target_ps90(1, 1, before_dispatch=lambda: True)
    assert not success and detail.startswith("PS90 motion not dispatched")
    assert not commands


@pytest.mark.parametrize("error", [-2, TimeoutError("native transport")])
def test_native_go_communication_loss_is_unconfirmed(replay, error):
    device, commands, _ = replay

    def go(unit, axis):
        commands.append((unit.value, axis.value))
        if isinstance(error, Exception):
            raise error
        return error

    device.lib = SimpleNamespace(PS90_GoTarget=go)
    success, detail = device._go_target_ps90(1, 1, before_dispatch=lambda: True)
    assert not success and detail.startswith("PS90 motion unconfirmed")
    assert commands == [(1, 1)]


@pytest.mark.parametrize("replace_at", ["baseline", "status", "count"])
def test_proof_cannot_span_socket_replacement(replay, replace_at):
    device, commands, replies = replay
    controller = device.lib._controller
    query = controller.query
    replies.extend(("100", "R", "200"))

    def replace(command, **options):
        result = query(command, **options)
        stage = "status" if command == "?ASTAT" else "count" if "PGO1" in commands else "baseline"
        if stage == replace_at:
            controller._socket = type(controller._socket)()
        return result

    controller.query = replace
    success, detail = device._go_target_ps90(1, 1)
    assert not success
    if replace_at == "baseline":
        assert detail.startswith("PS90 motion not dispatched")
        assert commands == ["?CNT1"]
    else:
        assert detail.startswith("PS90 motion unconfirmed")
        expected = ["?CNT1", "PGO1", "?ASTAT"]
        if replace_at == "count":
            expected.append("?CNT1")
        assert commands == expected
