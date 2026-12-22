"""Direct Ethernet transport for the VD2 lamp permit on the lab subnet."""

from contextlib import contextmanager
from pathlib import Path
import re
import socket
from time import monotonic

from .usb_gate import LampGate, LampGateError, LampGateState, LampGateTransportError


PORT = 8648
STATUS_PORT = 8649
TIMEOUT = 0.25


class EthernetLampConnection:
    def __init__(self, connection):
        self._socket = connection
        self._buffer = bytearray()
        self.requires_permit_renewal = True
        self.supports_ignition = False

    def close(self):
        try:
            self._socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._socket.close()

    def write(self, payload):
        try:
            self._socket.settimeout(TIMEOUT)
            self._socket.sendall(payload)
        except OSError as exc:
            raise LampGateTransportError("VD2 lamp gate Ethernet write failed") from exc

    def read_until(self, size, *, allow_timeout=False):
        data = self._buffer
        deadline = monotonic() + TIMEOUT
        try:
            while True:
                end = data.find(b"\n", 0, size)
                if end >= 0 or len(data) >= size:
                    length = end + 1 if end >= 0 else size
                    reply = bytes(data[:length])
                    del data[:length]
                    return reply
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                self._socket.settimeout(remaining)
                chunk = self._socket.recv(size - len(data))
                if not chunk:
                    raise LampGateTransportError("Arduino closed the Ethernet connection")
                data.extend(chunk)
        except TimeoutError as exc:
            if allow_timeout:
                return None
            raise LampGateTransportError("Arduino Ethernet reply timed out") from exc
        except OSError as exc:
            raise LampGateTransportError("VD2 lamp gate Ethernet read failed") from exc


class EthernetLampGate(LampGate):
    def __init__(self, host, key_file):
        super().__init__(None)
        self.host = host
        self.key_file = key_file

    @contextmanager
    def _open(self, *, monitor=False):
        try:
            key = Path(self.key_file).read_bytes().strip()
        except OSError as exc:
            raise LampGateTransportError("VD2 lamp gate Ethernet key is unavailable") from exc
        if re.fullmatch(rb"[0-9a-f]{32}", key) is None:
            raise LampGateTransportError("VD2 lamp gate Ethernet key is invalid")
        try:
            connection = socket.create_connection((self.host, STATUS_PORT if monitor else PORT), timeout=TIMEOUT)
        except OSError as exc:
            raise LampGateTransportError("VD2 lamp gate Ethernet connection failed") from exc
        with connection:
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            transport = EthernetLampConnection(connection)
            transport.write(b"VD2-LAMP/1 AUTH " + key + b"\n")
            try:
                reply = transport.read_until(size=32)
            except LampGateTransportError as exc:
                raise LampGateTransportError(f"VD2 lamp gate Ethernet authentication failed: {exc}") from exc
            if monitor:
                if reply != b"VD2-LAMP/1 AUTH OK MONITOR\r\n":
                    raise LampGateTransportError("Arduino monitor authentication failed")
            elif reply in {b"VD2-LAMP/1 AUTH OK LATCHED\r\n", b"VD2-LAMP/1 AUTH OK IGNITION\r\n"}:
                transport.requires_permit_renewal = False
                transport.supports_ignition = reply == b"VD2-LAMP/1 AUTH OK IGNITION\r\n"
            elif reply != b"VD2-LAMP/1 AUTH OK\r\n":
                raise LampGateTransportError("VD2 lamp gate Ethernet authentication failed")
            yield transport

    def _handshake(self, connection):
        return self._command(connection, "STATUS")

    def read_status(self):
        with self._lock, self._open() as connection:
            return self._handshake(connection)

    def read_last_drop(self):
        """Read the recorded cause on diagnostic firmware with the gate already idle."""
        with self._lock, self._open() as connection:
            if self._handshake(connection).relay_requested:
                raise LampGateError("Block the flash permit before opening diagnostics")
            connection.write(b"VD2-LAMP/1 DIAG\n")
            reply = connection.read_until(size=64)
            fields = reply.split()
            if (
                not reply.endswith(b"\n") or len(fields) != 5
                or fields[:2] != [b"VD2-LAMP/1", b"DIAG"]
                or any(value not in {b"0", b"1"} for value in fields[2:4])
                or fields[4] not in {b"BOOT", b"BLOCK", b"D2_LOW", b"A0_RANGE", b"A0_LOW", b"A0_UNSET", b"LEASE_EXPIRED", b"DISCONNECT", b"INVALID_COMMAND"}
            ):
                raise LampGateTransportError("Arduino returned an invalid diagnostic reply")
            return LampGateState(fields[2] == b"1", fields[3] == b"1"), fields[4].decode("ascii")
