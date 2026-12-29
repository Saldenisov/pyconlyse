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


class TimedBridge(Bridge):
    """Script blocking receives in virtual time, including late OS wake-ups."""

    def __init__(self):
        super().__init__()
        self.now = 0.0
        self.chunks = deque()
        self.read_limits = []
        self.write_limits = []
        self.late_wakeup = False

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def sendall(self, data):
        self.write_limits.append(self.timeout)
        super().sendall(data)

    def recv(self, size):
        if not self.timeout:
            raise BlockingIOError
        self.read_limits.append(self.timeout)
        if len(self.writes) == 1:
            return b"0\r"  # Pre-dispatch count, outside the confirmation budget.
        if not self.chunks:
            pytest.fail(f"Unexpected receive after {self.writes}")
        delay, chunk = self.chunks.popleft()
        if delay > self.timeout and not self.late_wakeup:
            self.sleep(self.timeout)
            raise socket.timeout("simulated bridge stalled")
        self.sleep(delay)
        return chunk


@pytest.fixture
def timed_adapter(monkeypatch, ps90_stream):
    import owis_ps90_tcp
    from DeviceServers.motion.owis import ps90_tcp_adapter

    wire = TimedBridge()
    adapter = ps90_tcp_adapter._PS90TcpAdapter("simulator", command_delay=0)
    adapter._controller._socket = wire
    monkeypatch.setattr(ps90_tcp_adapter, "time", wire)
    monkeypatch.setattr(owis_ps90_tcp, "time", wire)
    monkeypatch.setattr(ps90_stream, "monotonic", wire.monotonic)
    return adapter, wire


@pytest.mark.parametrize("chunks, limits, elapsed", [
    pytest.param([(0.01, b"T\r"), (0.01, b"20\r")], [1.5, 1.49], 0.02, id="fast"),
    pytest.param(
        [(0.1, b"O"), (0.2, b"K\r\nR"), (0.2, b"\r"), (0.7, b"2"), (0.1, b"0\r")],
        [1.5, 1.4, 1.2, 1.0, 0.3], 1.3, id="split-ack-status-count",
    ),
])
def test_confirmation_shares_budget_across_queries_and_chunks(timed_adapter, chunks, limits, elapsed):
    adapter, wire = timed_adapter
    wire.chunks.extend(chunks)
    assert adapter.PS90_GoTarget(0, 1) == 0
    assert wire.now == pytest.approx(elapsed)
    assert wire.writes == [b"?CNT1\r", b"PGO1\r", b"?ASTAT\r", b"?CNT1\r"]
    assert wire.read_limits == pytest.approx([5, *limits])
    assert wire.timeout == 5 and adapter._controller.synchronized


@pytest.mark.parametrize("chunks, elapsed, late", [
    pytest.param([(6, b"R\r")], 1.5, False, id="silent"),
    pytest.param([(1.3, b"T\r"), (1.3, b"20\r")], 1.5, False, id="two-slow-replies"),
    pytest.param([(0.4, b"R\r"), (0.5, b"2"), (0.8, b"0\r")], 1.5, False, id="trickle"),
    pytest.param([(0.4, b"R\r"), (0.5, b"2"), (0.1, b"")], 1, False, id="eof"),
    pytest.param([(0.5, b"T\r"), (1, b"20\r")], 1.5, False, id="at-deadline"),
    pytest.param([(1.6, b"T\r")], 1.6, True, id="late-complete-status"),
    pytest.param([(0.8, b"T\r"), (0.71, b"20\r")], 1.51, True, id="late-complete-count"),
])
def test_confirmation_loss_quarantines_wire_but_preserves_stop(timed_adapter, chunks, elapsed, late):
    from DeviceServers.motion.owis.ps90_tcp_adapter import GO_UNCONFIRMED

    adapter, wire = timed_adapter
    wire.chunks.extend(chunks)
    wire.late_wakeup = late
    assert adapter.PS90_GoTarget(0, 1) == GO_UNCONFIRMED
    assert wire.now == pytest.approx(elapsed)
    assert wire.timeout == 5 and not adapter._controller.synchronized
    wire.chunks.append((0, b"99\r"))
    assert adapter.PS90_GetPosition(0, 1) == -2
    assert adapter.PS90_Stop(0, 1) == 0
    assert wire.write_limits[-1] == 5
    expected = [b"?CNT1\r", b"PGO1\r", b"?ASTAT\r"]
    if len(chunks) > 1:
        expected.append(b"?CNT1\r")
    assert wire.writes == [*expected, b"STOP1\r"]
    assert list(wire.chunks) == [(0, b"99\r")]


def test_poll_delay_cannot_overrun_confirmation_or_shorten_next_query(timed_adapter):
    from DeviceServers.motion.owis.ps90_tcp_adapter import GO_UNCONFIRMED

    adapter, wire = timed_adapter
    adapter._controller.command_delay = 0.01
    wire.chunks.extend([(0.7, b"R\r"), (0.76, b"0\r"), (2, b"R\r")])
    assert adapter.PS90_GoTarget(0, 1) == GO_UNCONFIRMED
    assert wire.now == pytest.approx(0.02 + 1.5)  # Baseline and PGO have their own delays.
    assert wire.write_limits == pytest.approx([5, 5, 1.5, 0.79])
    assert wire.read_limits == pytest.approx([5, 1.49, 0.78])
    assert adapter._controller.synchronized
    assert adapter.PS90_GetAxisState(0, 1) == 3
    assert wire.read_limits[-1] == wire.timeout == 5


def test_confirmation_never_extends_a_shorter_socket_timeout(timed_adapter):
    from DeviceServers.motion.owis.ps90_tcp_adapter import GO_UNCONFIRMED

    adapter, wire = timed_adapter
    adapter._controller.timeout = wire.timeout = 0.25
    wire.chunks.append((0.3, b"T\r"))
    assert adapter.PS90_GoTarget(0, 1) == GO_UNCONFIRMED
    assert wire.now == wire.timeout == 0.25
    assert wire.read_limits == [0.25, 0.25]
    assert not adapter._controller.synchronized


def test_confirmation_skips_query_when_command_delay_would_consume_budget(timed_adapter):
    from DeviceServers.motion.owis.ps90_tcp_adapter import GO_UNCONFIRMED

    adapter, wire = timed_adapter
    adapter._controller.command_delay = 0.1
    wire.chunks.append((1.35, b"T\r"))
    assert adapter.PS90_GoTarget(0, 1) == GO_UNCONFIRMED
    assert wire.writes == [b"?CNT1\r", b"PGO1\r", b"?ASTAT\r"]
    assert adapter._controller.synchronized and wire.timeout == 5


def test_stalled_query_send_is_bounded_and_preserves_stop(timed_adapter):
    from DeviceServers.motion.owis.ps90_tcp_adapter import GO_UNCONFIRMED

    adapter, wire = timed_adapter
    sendall = wire.sendall

    def stall(data):
        sendall(data)
        if data == b"?ASTAT\r":
            wire.sleep(wire.timeout)
            raise socket.timeout("partial write")

    wire.sendall = stall
    assert adapter.PS90_GoTarget(0, 1) == GO_UNCONFIRMED
    assert wire.now == 1.5
    assert not adapter._controller.synchronized
    assert adapter.PS90_Stop(0, 1) == 0
    assert wire.write_limits == [5, 5, 1.5, 5]
    assert wire.writes == [b"?CNT1\r", b"PGO1\r", b"?ASTAT\r", b"STOP1\r"]


def test_expired_lock_wait_sends_no_query_and_keeps_stream_synchronized(timed_adapter):
    adapter, wire = timed_adapter

    class BusyLock:
        def acquire(self, *, timeout):
            wire.sleep(timeout)
            return False

    adapter._controller.exchange_lock = BusyLock()
    with pytest.raises(socket.timeout):
        adapter._controller.query("?ASTAT", deadline=wire.now + 0.2)
    assert wire.now == 0.2
    assert not wire.writes and adapter._controller.synchronized


def test_standalone_timeout_contract_unchanged():
    legacy = OwisPS90TCP("simulator")
    legacy.command_delay = 0
    legacy._socket = Bridge()
    assert legacy.query("?SERNUM") == ""
