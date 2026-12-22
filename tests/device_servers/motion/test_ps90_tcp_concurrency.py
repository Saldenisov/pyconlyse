"""Exercise the production PS90 adapter with a simulated socket."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest


@pytest.fixture
def adapter():
    from DeviceServers.motion.owis.ps90_tcp_adapter import _PS90TcpAdapter

    lib = _PS90TcpAdapter("simulator", command_delay=0)
    lib._microsteps = {1: 1, 2: 1}
    lib._controller._socket = object()
    return lib


@pytest.mark.parametrize("bad_axis", [1, 2])
def test_other_thread_cannot_rewrite_vendor_read_result(adapter, monkeypatch, bad_axis):
    from DeviceServers.motion.owis import ps90_vendor

    device = ps90_vendor.PS90VendorCalls()
    device.lib = adapter
    device._delay_lines_parameters = {1: {"pitch": 1.0}, 2: {"pitch": 1.0}}
    adapter._controller.query = lambda query: "" if query == f"?CNT{bad_axis}" else "200"
    read_finished = Event()
    resume = Event()

    def query_axis_one():
        waits = 0

        def delay(_):
            nonlocal waits
            waits += 1
            if waits == 2:
                # Vendor read has returned. GetReadError is the next call.
                read_finished.set()
                assert resume.wait(5)

        monkeypatch.setattr(ps90_vendor, "sleep", delay)
        return device._get_pos_ex_ps90(1, 1)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(query_axis_one)
        try:
            assert read_finished.wait(5)
            second = device._get_pos_ex_ps90(1, 2)
        finally:
            resume.set()
        first = future.result(timeout=5)
    results = {1: first, 2: second}
    assert results[bad_axis] == (False, "communication error")
    assert results[3 - bad_axis] == (1.0, "")


def test_same_axis_ready_result_belongs_to_the_status_call(adapter):
    statuses = iter(["M", "R"])
    adapter._controller.query = lambda _: next(statuses)
    assert adapter.PS90_GetAxisState(1, 1) == 3

    def other_read():
        assert adapter.PS90_GetAxisState(1, 1) == 3
        assert adapter.axis_ready_for_follow(1)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(other_read).result(timeout=5)
    assert not adapter.axis_ready_for_follow(1)


@pytest.mark.parametrize("second", ["read", "stop", "disconnect"])
def test_adapter_serializes_each_exchange_through_receive(adapter, second):
    controller = adapter._controller
    lock = controller.exchange_lock
    receiving, contending, release = Event(), Event(), Event()
    commands = []

    class ObservedLock:
        def __enter__(self):
            if lock.locked():
                contending.set()
            lock.acquire()

        def __exit__(self, *_):
            lock.release()

    class Socket:
        def sendall(self, command):
            commands.append(command)

        def recv(self, _size):
            if len(commands) == 1:
                receiving.set()
                assert release.wait(5)
                return b"200\r"
            return b"-100\r"

        def close(self):
            commands.append("closed")

    def drain():
        assert lock.locked()

    controller._socket = Socket()
    controller._drain_socket = drain
    controller.exchange_lock = ObservedLock()
    command, expected, last = {
        "read": (lambda: adapter.PS90_GetPosition(1, 2), -5000, b"?CNT2\r"),
        "stop": (lambda: adapter.PS90_Stop(1, 2), 0, b"STOP2\r"),
        "disconnect": (lambda: adapter.PS90_Disconnect(1), 0, "closed"),
    }[second]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(adapter.PS90_GetPosition, 1, 1)
        try:
            assert receiving.wait(5)
            other = pool.submit(command)
            assert contending.wait(5)
            assert commands == [b"?CNT1\r"]
        finally:
            release.set()
        assert first.result(timeout=5) == 10000
        assert other.result(timeout=5) == expected
    assert commands == [b"?CNT1\r", last]
    assert not lock.locked()
