"""Offline PS90 health and dispatch evidence, without issuing any real command."""

from types import SimpleNamespace

import pytest


class FalseConfirmation(AssertionError):
    """Only mark an observed false positive as an expected failure."""


@pytest.fixture
def replay(monkeypatch):
    from DeviceServers.motion.owis import ps90_tcp_adapter, ps90_vendor

    device = ps90_vendor.PS90VendorCalls()
    device.lib = ps90_tcp_adapter._PS90TcpAdapter("simulator", command_delay=0)
    device.lib._microsteps[1] = 1  # 200 counts/mm
    commands = []
    replies = []

    class Socket:
        def sendall(self, data):
            commands.append(data.decode("ascii").rstrip("\r"))

        def recv(self, _size):
            if not replies:
                pytest.fail(f"Unexpected read after {commands}")
            reply = replies.pop(0)
            if reply is None:
                raise TimeoutError
            return reply.encode("ascii")

    device.lib._controller._socket = Socket()
    device.lib._controller._drain_socket = lambda: None
    monkeypatch.setattr(ps90_vendor, "sleep", lambda _: None)
    # Advance beyond the deadline after one observation. Never sleep on hardware.
    clock = iter((0.0, 0.1, 2.0))
    monkeypatch.setattr(ps90_tcp_adapter, "time", SimpleNamespace(
        monotonic=lambda: next(clock), sleep=lambda _: None
    ))
    return device, commands, replies


missing_serial = pytest.mark.xfail(
    strict=True, raises=FalseConfirmation,
    reason="PS90_GetSerNumber substitutes a numeric zero for a missing serial reply",
)


@pytest.mark.parametrize("reply, expected", [
    (" 25010013\r", 25010013), ("garbage", -1),
    pytest.param("", -1, marks=missing_serial, id="empty"),
    pytest.param(None, -1, marks=missing_serial, id="timeout"),
])
def test_serial_reply_must_identify_the_controller(replay, reply, expected):
    device, commands, replies = replay
    replies.append(reply)
    actual = device._get_serial_number_ps90(1)
    assert commands == ["?SERNUM"]
    if expected == -1 and actual >= 0:
        raise FalseConfirmation(f"Missing serial accepted as {actual}")
    assert actual == expected


missing_count = pytest.mark.xfail(
    strict=True, raises=FalseConfirmation,
    reason="PS90_GoTarget accepts invalid count evidence as a displacement or a zero target",
)


@pytest.mark.parametrize("target, before, state, after, accepted", [
    pytest.param(1, "100", "T", "100", True, id="transition"),
    pytest.param(1, "100", "R", "105", True, id="displacement"),
    pytest.param(0, "0", "R", "-0", True, id="genuine-zero-target"),
    pytest.param(1, "100", "R", "100", False, id="no-motion"),
    pytest.param(1, "", "R", "100", False, marks=missing_count, id="empty-before"),
    pytest.param(1, "bad", "R", "100", False, marks=missing_count, id="malformed-before"),
    pytest.param(1, "100", "R", "bad", False, marks=missing_count, id="malformed-after"),
    pytest.param(0, "0", "R", None, False, marks=missing_count, id="timeout-at-zero"),
    pytest.param(1, "100", "R", "inf", False, marks=missing_count, id="nonfinite-after"),
])
def test_dispatch_requires_movement_or_a_verified_target(
    replay, target, before, state, after, accepted
):
    device, commands, replies = replay
    replies.extend((before, state, after))
    assert device._set_target_ex_ps90(1, 1, target) == (True, "")
    success, detail = device._go_target_ps90(1, 1)
    assert commands[:2] == [f"PSET1={target * 200}", "?CNT1"]
    assert commands.count("PGO1") <= 1
    if success:
        assert commands[2:] == ["PGO1", "?ASTAT", "?CNT1"]
        if not accepted:
            raise FalseConfirmation(f"Accepted {before!r} -> {after!r} at ASTAT {state}")
    assert success is accepted
    assert bool(detail) is not accepted
