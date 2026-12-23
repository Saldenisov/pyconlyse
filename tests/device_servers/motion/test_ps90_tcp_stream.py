"""Untagged PS90 responses on a simulated Ethernet to serial adapter."""

from collections import deque
import socket

import pytest

from owis_ps90_tcp import OwisPS90TCP


class Bridge:
    def __init__(self):
        self.writes = []
        self.pending = deque()
        self.next_chunks = []
        self.timeout = 5
        self.closed = False

    def sendall(self, data):
        self.writes.append(data)
        self.pending.extend(self.next_chunks)
        self.next_chunks = []

    def recv(self, size):
        if not self.pending:
            if self.timeout == 0:
                raise BlockingIOError
            raise socket.timeout
        chunk = self.pending.popleft()
        if isinstance(chunk, Exception):
            raise chunk
        if len(chunk) > size:
            self.pending.appendleft(chunk[size:])
        return chunk[:size]

    def gettimeout(self):
        return self.timeout

    def setblocking(self, block):
        assert not block
        self.timeout = 0

    def settimeout(self, value):
        self.timeout = value

    def connect(self, address):
        assert address == ("simulator", 8777)

    def close(self):
        self.closed = True


@pytest.fixture
def ps90_stream():
    # The offline Tango harness isolates DeviceServers imports per test.
    import DeviceServers.motion.owis.ps90_stream as stream
    return stream


@pytest.fixture
def link():
    link = OwisPS90TCP("simulator", framed=True)
    link.command_delay = 0
    link._socket = Bridge()
    return link


def partitions(data):
    for cuts in range(1 << (len(data) - 1)):
        chunks = []
        start = 0
        for index in range(len(data) - 1):
            if cuts & (1 << index):
                chunks.append(data[start:index + 1])
                start = index + 1
        yield [*chunks, data[start:]]


@pytest.mark.parametrize("data,expected", [
    (b"12345\r", 12345), (b"-10240\r", -10240),
    (b"25010013\r", "25010013"), (b"OK\r12345\r", 12345),
])
def test_all_608_chunk_partitions(link, data, expected):
    for chunks in partitions(data):
        if data.startswith(b"OK"):
            link.set_target(1, 0)
        link._socket.next_chunks = chunks
        if isinstance(expected, str):
            assert link.get_serial_number() == expected
        else:
            assert link.get_position(1, strict=True) == expected
        assert link._socket.timeout == 5


@pytest.mark.parametrize("ending", [b"\r", b"\n", b"\r\n"])
def test_split_ack_during_drain_and_split_line_terminator(link, ending):
    sock = link._socket
    sock.next_chunks = [b"O"]
    link.set_target(1, 0)
    sock.next_chunks = [b"K", ending, b"25" + ending[:1]]
    assert link.query("?CNT1") == "25"
    sock.next_chunks = [ending[1:] + b"31" + ending]
    assert link.query("?CNT2") == "31"
    assert sock.writes == [b"PSET1=0\r", b"?CNT1\r", b"?CNT2\r"]


@pytest.mark.parametrize("chunks", [
    [b"12", b""], [b"12"], [b"123\r9\r"], [b"1\xff\r"], [b"1\r2"],
    [b"8" * 4096], [ConnectionResetError()], [b"OK\r1\r"],
])
def test_ambiguous_stream_only_allows_stop_until_replaced(link, chunks, monkeypatch):
    old = link._socket
    old.next_chunks = chunks
    with pytest.raises(OSError):
        link.query("?CNT3")
    old.pending.append(b"555\r")
    assert link.connected and not link.synchronized and not link.connect()
    for cmd in ("?CNT3", "PGO3", "PSET3=0", "INIT3", "MON3", "MOFF3", "STOP32"):
        with pytest.raises(ConnectionError):
            link.send_command(cmd, expect_response=cmd.startswith("?"))
    link.stop(3)
    assert old.writes == [b"?CNT3\r", b"STOP3\r"]
    assert not link.synchronized
    link.disconnect()
    new = Bridge()
    monkeypatch.setattr(socket, "socket", lambda *args: new)
    assert link.connect() and link.synchronized and old.closed
    new.next_chunks = [b"321\r"]
    assert link.query("?CNT3") == "321"
    assert new.writes == [b"?CNT3\r"]


def test_partial_pre_query_ack_cannot_turn_into_axis_status(link, ps90_stream):
    link._socket.next_chunks = [b"O"]
    link.set_target(3, 0)
    link._socket.next_chunks = [b"R\r"]
    with pytest.raises(ps90_stream.ProtocolError):
        link.query("?ASTAT")


def test_stale_data_before_first_query_is_not_a_fresh_reply(link, ps90_stream):
    link._socket.pending.append(b"456\r")
    with pytest.raises(ps90_stream.ProtocolError):
        link.query("?CNT3")
    assert not link.synchronized and not link._socket.writes


def test_partial_replies_share_one_timeout(link, monkeypatch, ps90_stream):
    clock = iter([0.0, 3.0, 5.1])
    monkeypatch.setattr(ps90_stream, "monotonic", lambda: next(clock))
    link._socket.next_chunks = [b"1", b"2", b"3\r"]
    with pytest.raises(socket.timeout):
        link.get_position(3, strict=True)
    assert not link.synchronized and link._socket.timeout == 5
    assert link._socket.writes == [b"?CNT3\r"]


def test_standalone_timeout_contract_unchanged():
    legacy = OwisPS90TCP("simulator")
    legacy.command_delay = 0
    legacy._socket = Bridge()
    assert legacy.query("?SERNUM") == ""
