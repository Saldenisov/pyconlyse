"""Three-axis PS90 bring-up over an in-memory bridge and a virtual clock."""

from collections import Counter
from types import SimpleNamespace

import pytest
from tests.device_servers.motion.test_ps90_tcp_stream import Bridge


class Clock:
    def __init__(self):
        self.elapsed = 0.0
        self.sleeps = Counter()

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.sleeps[seconds] += 1
        self.elapsed += seconds


class StartupBridge(Bridge):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.reply_delay = 0.0
        self.status = "RRRUUUUUU"
        self.drop = None
        self.registers = {f"MCSTP{i}": "16" for i in (1, 2, 3)}

    @property
    def commands(self):
        return [data.decode("ascii").removesuffix("\r") for data in self.writes]

    def sendall(self, data):
        command = data.decode("ascii").removesuffix("\r")
        if command.startswith("?") and command != self.drop:
            reply = self.status if command == "?ASTAT" else self.registers[command[1:]]
            self.next_chunks = [(reply + "\r").encode("ascii")]
        elif "=" in command:
            register, value = command.split("=")
            self.registers[register] = value
        super().sendall(data)

    def recv(self, size):
        if self.timeout:
            self.clock.elapsed += self.reply_delay if self.pending else self.timeout
        return super().recv(size)


@pytest.fixture
def startup(monkeypatch):
    import owis_ps90_tcp as tcp
    from DeviceServers.motion.owis import DS_OWIS_PS90 as PS90
    from DeviceServers.motion.owis import ps90_stream, ps90_tcp_adapter, ps90_vendor

    clock = Clock()
    wire = StartupBridge(clock)
    monkeypatch.setattr(tcp, "time", clock)
    monkeypatch.setattr(ps90_tcp_adapter, "time", clock)
    monkeypatch.setattr(ps90_stream, "monotonic", clock.monotonic)
    monkeypatch.setattr(ps90_vendor, "sleep", clock.sleep)
    monkeypatch.setattr(PS90, "sleep", clock.sleep)
    monkeypatch.setattr(tcp.socket, "socket", lambda *_: wire)

    device = PS90.DS_OWIS_PS90()
    device.device_id = "1"
    device.friendly_name = "simulator"
    device.controller_ip = "simulator"
    device._device_id_internal = -1
    device._read_power_dependency_state = lambda: (True, "simulated supply")
    device.info = device.error = lambda *_: None
    device._delay_lines_parameters = {
        axis: dict(
            pitch=1,
            revolution=200,
            gear_ratio=1,
            speed=axis,
            acceleration=4000,
            limit_min=-10,
            limit_max=10,
            state=PS90.DevState.OFF,
        )
        for axis in (3, 1, 2)
    }
    return SimpleNamespace(device=device, wire=wire, clock=clock, states=PS90.DevState)


def axis_sequence(axis):
    profile = [
        f"AMPSHNT{axis}=0",
        f"?AMPSHNT{axis}",
        f"HOLCUR{axis}=38",
        f"?HOLCUR{axis}",
        f"DRICUR{axis}=50",
        f"?DRICUR{axis}",
    ]
    return [
        f"AXIS{axis}=1",
        *profile,
        f"INIT{axis}",
        "?ASTAT",
        f"ABSOL{axis}=1",
        f"?MCSTP{axis}",
        f"PVEL{axis}={51200 * axis}",
        f"ACC{axis}=4000",
        *profile,
    ]


@pytest.mark.parametrize("reply_delay", [0.0, 0.1])
def test_three_axes_apply_both_verified_profiles_without_motion(startup, reply_delay):
    device, wire, clock = startup.device, startup.wire, startup.clock
    wire.reply_delay = reply_delay
    assert device.turn_on_local() == 0
    assert device.get_state() == startup.states.ON
    assert device.hardware_connection_state() == "READY"
    assert device.initialization_state() == "SUCCEEDED"
    assert wire.commands == axis_sequence(1) + axis_sequence(2) + axis_sequence(3)
    # One connect, six vendor calls per axis, and 57 paced wire commands.
    # Both profiles wait before each of three current readbacks per axis.
    assert clock.sleeps == {0.005: 1 + 6 * 3 + 57, 0.05: 2 * 3 * 3}
    assert clock.elapsed == pytest.approx(1.280 + 24 * reply_delay)


def test_lost_current_readback_costs_one_timeout_and_ends_wire_io(startup):
    device, wire = startup.device, startup.wire
    wire.drop = "?HOLCUR2"
    assert "axis 2 init failed" in device.turn_on_local()
    assert device.get_state() == startup.states.FAULT
    assert device.initialization_state() == "FAILED"
    assert wire.commands == axis_sequence(1) + axis_sequence(2)[:5]
    assert not device.lib._controller.synchronized
    assert 5.0 <= startup.clock.elapsed < 6.0


@pytest.mark.parametrize("status", ["III", "ERROR"])
def test_nonready_or_diagnostic_status_never_authorizes_setup(startup, status):
    device, wire = startup.device, startup.wire
    # The two R characters in ERROR are not ready bits for axes 2 and 3.
    wire.status = status
    result = device.turn_on_local()
    for axis in (1, 2, 3):
        assert f"axis {axis} init failed" in result
    assert device.get_state() == startup.states.FAULT
    assert device.initialization_state() == "FAILED"
    assert [cmd for cmd in wire.commands if cmd != "?ASTAT"] == [
        cmd for axis in (1, 2, 3) for cmd in axis_sequence(axis)[:8]
    ]
    # Each axis has a fresh 6 s readiness deadline, with 55 ms per poll.
    if status == "III":
        assert wire.commands.count("?ASTAT") == 3 * 110
        assert 18.0 < startup.clock.elapsed < 19.0
