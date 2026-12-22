from contextlib import contextmanager
from socket import socket
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from DeviceServers.control.vd2_lamp_gate import ethernet_gate
from DeviceServers.control.vd2_lamp_gate import usb_gate
from DeviceServers.control.vd2_lamp_gate.ethernet_gate import EthernetLampConnection, EthernetLampGate
from DeviceServers.control.vd2_lamp_gate.status_monitor import EthernetLampMonitor
from DeviceServers.control.vd2_lamp_gate.usb_gate import LampGateTransportError


@pytest.mark.parametrize(("authorized", "profile"), [(True, b""), (True, b" LATCHED"), (True, b" IGNITION"), (False, b"")])
def test_ethernet_session_authenticates_before_any_relay_command(tmp_path, monkeypatch, authorized, profile):
    key = b"a" * 32
    key_file = tmp_path / "key"
    key_file.write_bytes(key)
    commands = []
    now = [100.0]
    monkeypatch.setattr(usb_gate, "monotonic", lambda: now[0])

    with socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(2)
        monkeypatch.setattr(ethernet_gate, "PORT", server.getsockname()[1])

        def serve():
            conn, _ = server.accept()
            with conn, conn.makefile("rb") as stream:
                conn.settimeout(2)
                commands.append(stream.readline())
                if not authorized:
                    return
                conn.sendall(b"VD2-LAMP/1 AUTH OK" + profile + b"\r\n")
                relay = False
                for command in stream:
                    commands.append(command)
                    if command == b"VD2-LAMP/1 ARM\n":
                        relay = True
                    elif command == b"VD2-LAMP/1 BLOCK\n":
                        relay = False
                    conn.sendall(command.rstrip() + (b" 1 1\r\n" if relay else b" 1 0\r\n"))

        thread = Thread(target=serve)
        thread.start()
        controller = EthernetLampGate("127.0.0.1", key_file)
        try:
            if authorized:
                with controller.capture(illuminated=True) as check:
                    assert check().relay_requested
                    now[0] += 5.0
                    assert check(refresh=True).relay_requested
            else:
                with pytest.raises(LampGateTransportError, match="authentication failed"), controller.session():
                    pytest.fail("Unauthenticated capture entered")
        finally:
            thread.join(timeout=3)
    assert not thread.is_alive()
    expected = [b"VD2-LAMP/1 AUTH " + key + b"\n"]
    if authorized:
        readback = b"STATUS" if profile else b"KEEP"
        expected += [b"VD2-LAMP/1 " + command + b"\n" for command in (b"STATUS", b"BLOCK", b"ARM", readback, b"BLOCK")]
    assert commands == expected


def test_read_only_monitor_receives_d2_edges_and_answers_one_manual_status(tmp_path, monkeypatch):
    key = b"a" * 32
    key_file = tmp_path / "key"
    key_file.write_bytes(key)
    edge = Event()
    commands = []

    with socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(3)
        monkeypatch.setattr(ethernet_gate, "STATUS_PORT", server.getsockname()[1])

        def serve():
            conn, _ = server.accept()
            with conn, conn.makefile("rb") as stream:
                conn.settimeout(3)
                commands.append(stream.readline())
                conn.sendall(b"VD2-LAMP/1 AUTH OK MONITOR\r\nVD2-LAMP/1 EVENT 0 0\r\n")
                if edge.wait(3):
                    conn.sendall(b"VD2-LAMP/1 EVENT 1 0\r\n")
                    commands.append(stream.readline())
                    conn.sendall(b"VD2-LAMP/1 EVENT 0 0\r\nVD2-LAMP/1 STATUS 1 0\r\n")
                    commands.extend(stream)

        thread = Thread(target=serve)
        thread.start()
        monitor = EthernetLampMonitor(EthernetLampGate("127.0.0.1", key_file))

        def wait_for_level(level):
            deadline = monotonic() + 2
            while monotonic() < deadline:
                state, observed_at = monitor.status()
                if state is not None and state.glow_present == level:
                    assert not state.relay_requested
                    assert observed_at
                    return
                sleep(0.01)
            pytest.fail(f"Monitor did not receive D2 level {level}")

        try:
            wait_for_level(False)
            assert monitor.edges() == {"last_d2_fall": None, "d2_falls": 0}
            edge.set()
            wait_for_level(True)
            state, _ = monitor.status(refresh=True)
            assert state.glow_present and not state.relay_requested
            assert monitor.edges()["d2_falls"] == 1
            assert monitor.edges()["last_d2_fall"]
            monitor.status(refresh=True)  # Rapid clicks share the last reply.
        finally:
            monitor.close()
            thread.join(timeout=3)
    assert not thread.is_alive()
    assert commands == [b"VD2-LAMP/1 AUTH " + key + b"\n", b"VD2-LAMP/1 STATUS\n"]


def test_unconfirmed_status_closes_the_latched_socket(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(usb_gate, "monotonic", lambda: now[0])
    commands = []
    closed = []

    class Connection:
        def close(self):
            closed.append(True)

    def exchange(_connection, name):
        commands.append(name)
        if name == "STATUS":
            raise LampGateTransportError("STATUS acknowledgement missing")
        return usb_gate.LampGateState(True, name == "ARM")

    session = usb_gate.LampGateSession(Connection(), exchange, renew_permit=False)
    session.enable()
    now[0] += 2.0
    with pytest.raises(LampGateTransportError, match="STATUS acknowledgement"):
        session.check(refresh=True)
    with pytest.raises(LampGateTransportError, match="STATUS acknowledgement"):
        session.close()
    assert commands == ["BLOCK", "ARM", "STATUS"]
    assert closed == [True]


@pytest.mark.parametrize(("timed_out", "message"), [
    (False, "closed the Ethernet connection"),
    (True, "Ethernet reply timed out"),
])
def test_ethernet_distinguishes_closed_socket_and_read_timeout(timed_out, message):
    class FakeSocket:
        def settimeout(self, _):
            pass

        def recv(self, _):
            if timed_out:
                raise TimeoutError
            return b""

    with pytest.raises(LampGateTransportError, match=message):
        EthernetLampConnection(FakeSocket()).read_until(size=32)


def test_idle_diagnostics_distinguish_a_prior_d2_drop_from_current_high(monkeypatch):
    commands = []

    class Connection:
        def write(self, payload):
            commands.append(payload)

        def read_until(self, size):
            if commands[-1] == b"VD2-LAMP/1 STATUS\n":
                return b"VD2-LAMP/1 STATUS 1 0\r\n"
            return b"VD2-LAMP/1 DIAG 1 0 D2_LOW\r\n"

    @contextmanager
    def open_connection():
        yield Connection()

    gate = EthernetLampGate("127.0.0.1", "unused")
    monkeypatch.setattr(gate, "_open", open_connection)
    state, cause = gate.read_last_drop()
    assert state.glow_present and not state.relay_requested
    assert cause == "D2_LOW"
    assert commands == [b"VD2-LAMP/1 STATUS\n", b"VD2-LAMP/1 DIAG\n"]


def test_reconnect_replaces_monitor_and_verifies_new_status_only(tmp_path, monkeypatch):
    key = b"b" * 32
    key_file = tmp_path / "key"
    key_file.write_bytes(key)
    commands = []
    with socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(7)
        monkeypatch.setattr(ethernet_gate, "STATUS_PORT", server.getsockname()[1])

        def serve():
            for value in (b"0", b"1"):
                conn, _ = server.accept()
                with conn, conn.makefile("rb") as stream:
                    conn.settimeout(7)
                    commands.append(stream.readline())
                    conn.sendall(b"VD2-LAMP/1 AUTH OK MONITOR\r\n")
                    commands.append(stream.readline())
                    conn.sendall(b"VD2-LAMP/1 STATUS " + value + b" 0\r\n")
                    commands.extend(stream)

        thread = Thread(target=serve, daemon=True)
        thread.start()
        monitor = EthernetLampMonitor(EthernetLampGate("127.0.0.1", key_file))
        try:
            assert monitor.reconnect()
            assert not monitor.status()[0].glow_present
            assert monitor.reconnect()
            assert monitor.status()[0].glow_present
        finally:
            monitor.close()
            thread.join(2)
        assert commands == [b"VD2-LAMP/1 AUTH " + key + b"\n", b"VD2-LAMP/1 STATUS\n"] * 2
