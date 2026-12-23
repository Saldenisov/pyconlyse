"""PS90 TCP conversion and lifetime tests using the real adapter with a fake wire."""

import pytest


class Wire:
    def __init__(self):
        self.commands = []
        self.replies = []

    def sendall(self, data):
        self.commands.append(data.decode("ascii").rstrip("\r"))

    def recv(self, _size):
        if not self.replies:
            pytest.fail(f"unexpected read after {self.commands}")
        reply = self.replies.pop(0)
        if reply is None:
            raise TimeoutError
        return (reply + "\r").encode("ascii")

    def close(self):
        pass


@pytest.fixture
def adapter(monkeypatch):
    from DeviceServers.motion.owis.ps90_tcp_adapter import _PS90TcpAdapter

    lib = _PS90TcpAdapter("simulator", command_delay=0)
    controller = lib._controller
    controller._socket = Wire()
    controller._drain_socket = lambda: None
    monkeypatch.setattr(controller, "connect", lambda: pytest.fail("unexpected reconnect"))
    return lib


@pytest.mark.parametrize("factor", ["", "bad", "0", "-1", "1.5", "5_0", None])
def test_bad_microsteps_cannot_publish_position_or_cache_a_default(adapter, factor):
    wire = adapter._controller._socket
    wire.replies.extend(["10000", factor])
    assert adapter.PS90_GetPosition(1, 1) == -2
    assert adapter.PS90_GetReadError(1) == -2
    assert wire.commands == ["?CNT1", "?MCSTP1"]
    assert 1 not in adapter._microsteps


@pytest.mark.parametrize("method", ["PS90_SetTargetEx", "PS90_SetPosFEx", "PS90_SetPositionEx"])
def test_failed_scale_lookup_blocks_converted_writes(adapter, method):
    wire = adapter._controller._socket
    wire.replies.append("bad")
    assert getattr(adapter, method)(1, 1, 2.0) == -2
    assert wire.commands == ["?MCSTP1"]
    assert not adapter._target_counts


def test_verified_scale_is_cached_per_axis_for_conversion_in_both_directions(adapter):
    wire = adapter._controller._socket
    wire.replies.extend(["10000", "50", "-10000", "25"])
    assert adapter.PS90_GetPosition(1, 1) == 10000
    assert adapter.PS90_GetTargetEx(1, 1) == -10000
    assert adapter.PS90_SetTargetEx(1, 1, 1.0) == 0
    assert adapter.PS90_SetTargetEx(1, 2, 1.0) == 0
    assert wire.commands == [
        "?CNT1", "?MCSTP1", "?PSET1", "PSET1=10000", "?MCSTP2", "PSET2=5000"
    ]


@pytest.mark.parametrize("reply", ["", "garbage", "nan", "inf", "1_0", None])
def test_bad_target_is_not_a_valid_zero(adapter, reply):
    wire = adapter._controller._socket
    wire.replies.append(reply)
    adapter._microsteps[1] = 50
    assert adapter.PS90_GetTargetEx(1, 1) == -2
    assert adapter.PS90_GetReadError(1) == -2
    assert wire.commands == ["?PSET1"]


def test_reconnect_discards_scale_and_dispatch_evidence(adapter, monkeypatch):
    controller = adapter._controller
    controller._socket.replies.extend(["R", "50"])
    assert adapter.PS90_GetAxisState(1, 1) == 3
    assert adapter.axis_ready_for_follow(1)
    assert adapter.PS90_SetTargetEx(1, 1, 1.0) == 0
    assert adapter.PS90_Disconnect(1) == 0
    assert adapter.PS90_GetPosition(1, 1) == -2
    assert adapter.PS90_SetTargetEx(1, 1, 1.0) == -2
    assert adapter.PS90_MotorOn(1, 1) == -2
    assert adapter.PS90_Stop(1, 1) == -2
    assert not adapter.axis_ready_for_follow(1)
    assert not adapter._target_counts

    new_wire = Wire()

    def connect():
        controller._socket = new_wire
        return True

    monkeypatch.setattr(controller, "connect", connect)
    assert adapter.PS90_Connect(1) == 0
    new_wire.replies.extend(["-0", "25"])
    assert adapter.PS90_GetTargetEx(1, 1) == 0
    assert adapter.PS90_GetReadError(1) == 0
    assert adapter.PS90_SetTargetEx(1, 1, 1.0) == 0
    assert new_wire.commands == ["?PSET1", "?MCSTP1", "PSET1=5000"]


def test_scale_timeout_blocks_connect_reuse_but_keeps_stop_on_original_socket(adapter):
    controller = adapter._controller
    wire = controller._socket
    wire.replies.extend(["R", "10000", None])
    assert adapter.PS90_GetAxisState(1, 1) == 3
    assert adapter.PS90_GetPosition(1, 1) == -2
    assert controller.connected and not controller.synchronized
    assert not adapter.axis_ready_for_follow(1)
    assert adapter.PS90_Connect(1) == 5
    assert adapter.PS90_GetTargetEx(1, 1) == -2
    assert adapter.PS90_SetTargetEx(1, 1, 0.0) == -2
    assert adapter.PS90_Stop(1, 1) == 0
    assert not controller.synchronized
    assert wire.commands == ["?ASTAT", "?CNT1", "?MCSTP1", "STOP1"]


def test_bad_but_complete_scale_can_be_replaced_by_a_verified_one(adapter):
    wire = adapter._controller._socket
    wire.replies.extend(["?", "+1"])
    assert adapter.PS90_SetTargetEx(1, 1, 1.0) == -2
    assert adapter.PS90_SetTargetEx(1, 1, 1.0) == 0
    assert wire.commands == ["?MCSTP1", "?MCSTP1", "PSET1=200"]


def test_scale_reply_from_retired_session_cannot_arm_write_on_replacement(adapter):
    controller = adapter._controller
    old = controller._socket
    old.replies.append("50")
    query = controller.query
    new = Wire()

    def replace(command):
        reply = query(command)
        assert adapter.PS90_Disconnect(1) == 0
        controller._socket = new
        return reply

    controller.query = replace
    assert adapter.PS90_SetTargetEx(1, 1, 1.0) == -2
    assert old.commands == ["?MCSTP1"]
    assert not new.commands
    assert not adapter._microsteps


@pytest.mark.parametrize("profile", [False, True])
def test_unanswered_current_query_never_causes_a_fallback_or_retry_write(adapter, profile, monkeypatch):
    from DeviceServers.motion.owis import ps90_tcp_adapter

    wire = adapter._controller._socket
    wire.replies.append(None)
    if profile:
        from types import SimpleNamespace
        monkeypatch.setattr(ps90_tcp_adapter, "time", SimpleNamespace(sleep=lambda _: None))
        assert not adapter.apply_ovis_current_profile(1)[0]
        assert wire.commands == ["AMPSHNT1=0", "?AMPSHNT1"]
    else:
        assert adapter.PS90_SetDriveCurrent(1, 1, 2.0) == -2
        assert wire.commands == ["?AMPSHNT1"]
    assert not adapter._controller.synchronized
