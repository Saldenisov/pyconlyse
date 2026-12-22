from threading import Event

import pytest

from DeviceServers.control.vd2_lamp_gate import usb_gate
from DeviceServers.control.vd2_lamp_gate.usb_gate import LampGate, LampGateError


class FakeUno:
    def __init__(self, glow=True):
        self.glow = glow
        self.relay = False
        self.commands = []
        self.kept = Event()
        self.reply = b""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def write(self, payload):
        protocol, command = payload.decode("ascii").split()
        assert protocol == "VD2-LAMP/1"
        self.commands.append(command)
        if command == "BLOCK" or not self.glow:
            self.relay = False
        elif command == "ARM":
            self.relay = True
        self.reply = f"{protocol} {command} {int(self.glow)} {int(self.relay)}\r\n".encode("ascii")
        if command == "KEEP":
            self.kept.set()

    def read_until(self, size):
        return self.reply[:size]


def gate(uno):
    return LampGate("mock", serial_factory=lambda *_args, **_kwargs: uno)


def test_bruit_blocks_relay_even_when_glow_is_present():
    uno = FakeUno()
    uno.relay = True
    with gate(uno).capture(illuminated=False) as check:
        check()
        assert not uno.relay
    assert uno.commands[0:2] == ["STATUS", "BLOCK"]
    assert "ARM" not in uno.commands
    assert uno.commands[-1] == "BLOCK"


def test_illuminated_capture_refreshes_lease_and_releases_after_capture():
    uno = FakeUno()
    with gate(uno).capture(illuminated=True):
        assert uno.relay
        assert uno.kept.wait(2)
    assert uno.commands[0:3] == ["STATUS", "BLOCK", "ARM"]
    assert uno.commands[-1] == "BLOCK"
    assert not uno.relay


def test_illuminated_capture_requires_glow():
    uno = FakeUno(glow=False)
    controller = gate(uno)
    with pytest.raises(LampGateError, match="lost glow"), controller.capture(illuminated=True):
        pytest.fail("Capture entered without glow")
    assert "Arduino did not confirm simmer" in controller.faults[-1]["message"]
    assert "D2" not in controller.faults[-1]["message"].split()
    assert controller.faults[-1]["at"]
    assert uno.commands[-1] == "BLOCK"


def test_loss_of_glow_invalidates_capture_and_permission_is_not_rearmed():
    uno = FakeUno()
    with pytest.raises(LampGateError, match="lost glow"), gate(uno).capture(illuminated=True):
        uno.glow = False
        assert uno.kept.wait(2)
    assert uno.commands.count("ARM") == 1
    assert uno.commands[-1] == "BLOCK"
    assert not uno.relay


def test_exception_during_capture_releases_permission():
    uno = FakeUno()
    with pytest.raises(ValueError, match="camera timeout"), gate(uno).capture(illuminated=True):
        raise ValueError("camera timeout")
    assert uno.commands[-1] == "BLOCK"
    assert not uno.relay


def test_missing_heartbeat_reply_invalidates_capture():
    class LostHeartbeat(FakeUno):
        def read_until(self, size):
            return b"" if self.commands[-1] == "KEEP" else super().read_until(size)

    uno = LostHeartbeat()
    with pytest.raises(LampGateError, match="did not acknowledge KEEP"), gate(uno).capture(illuminated=True):
        assert uno.kept.wait(2)
    assert uno.commands.count("ARM") == 1
    assert uno.commands[-1] == "BLOCK"


def test_web_can_block_between_operations_without_reopening_usb():
    uno = FakeUno()
    opens = []

    def connect(*args, **kwargs):
        opens.append((args, kwargs))
        return uno

    controller = LampGate("mock", serial_factory=connect, keep_open=True)
    with controller.capture(illuminated=True):
        assert uno.relay
    assert not uno.relay
    with controller.capture(illuminated=False):
        assert not uno.relay
    assert len(opens) == 1
    assert uno.commands.count("ARM") == 1
    assert uno.commands[-1] == "BLOCK"


@pytest.mark.parametrize(("illuminated", "periodic"), [(False, "STATUS"), (True, "KEEP")])
def test_status_refresh_respects_poll_interval_without_delaying_block(monkeypatch, illuminated, periodic):
    now = 100.0
    monkeypatch.setattr(usb_gate, "monotonic", lambda: now)
    uno = FakeUno()
    with gate(uno).session() as session:
        if illuminated:
            session.enable()
        initial = uno.commands.copy()
        for elapsed in (.1, .25, .75, .99):
            now = 100.0 + elapsed
            session.check(refresh=True)
        assert uno.commands == initial
        now = 101.0
        assert session.check(refresh=True).relay_requested is illuminated
        session.check(refresh=True)
        assert uno.commands == [*initial, periodic]
    assert uno.commands[-1] == "BLOCK"
    assert not uno.relay
