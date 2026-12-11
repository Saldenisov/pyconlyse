"""Software-only contracts for read-only device discovery snapshots."""

import ast
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest


BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import device_snapshot_service as snapshot_module
from device_snapshot_service import DeviceSnapshotService


class FakeDatabase:
    def __init__(self, devices, infos=None):
        self.devices = list(devices)
        self.infos = dict(infos or {})

    def get_device_exported(self, _pattern):
        return list(self.devices)

    def get_device_info(self, device_name):
        value = self.infos.get(device_name)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise RuntimeError("missing device info")
        return value


class DeferredThread:
    created = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.started = False
        self.created.append(self)

    def start(self):
        self.started = True


def test_snapshot_service_is_import_inert_and_has_no_web_or_tango_imports():
    source = (BACKEND / "device_snapshot_service.py").read_text(encoding="utf-8")
    imported_modules = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)

    assert imported_modules == {"concurrent.futures", "logging", "math", "threading", "time", "typing"}


def test_collect_filters_sorts_and_preserves_read_only_error_shape():
    infos = {
        "z/device": SimpleNamespace(ds_full_name="server/z", class_name="ZClass"),
        "a/device": RuntimeError("DB info unavailable"),
        "dserver/test": SimpleNamespace(ds_full_name="server/d", class_name="DClass"),
        "tango/admin/test": SimpleNamespace(ds_full_name="server/t", class_name="TClass"),
    }
    database = FakeDatabase(infos, infos)

    def read_device(device_name, server_name, dev_class):
        if device_name == "z/device":
            return "ON", server_name, dev_class
        if device_name == "a/device":
            raise RuntimeError("device offline")
        return "STANDBY", server_name, dev_class

    service = DeviceSnapshotService(lambda: database, read_device)
    devices = service.collect(probe_state=True, include_dserver=False, include_admin=False)

    assert devices == [
        {
            "name": "a/device",
            "state": "UNKNOWN",
            "server": None,
            "class": None,
            "available": False,
        },
        {
            "name": "z/device",
            "state": "ON",
            "server": "server/z",
            "class": "ZClass",
            "available": True,
        },
    ]
    all_devices = service.collect(probe_state=False, include_dserver=True, include_admin=True)
    assert [item["name"] for item in all_devices] == [
        "a/device",
        "dserver/test",
        "tango/admin/test",
        "z/device",
    ]
    assert all_devices[0]["available"] is True
    assert all_devices[0]["state"] == "UNKNOWN"


def test_snapshot_cache_is_keyed_fresh_and_stale_refresh_is_one_flight():
    now = [100.0]
    calls = []
    database = FakeDatabase(["device/test"])

    def collect_device(device_name, server_name, dev_class):
        calls.append(device_name)
        return "ON", server_name, dev_class

    DeferredThread.created.clear()
    service = DeviceSnapshotService(
        lambda: database,
        collect_device,
        clock=lambda: now[0],
        thread_factory=DeferredThread,
    )

    fresh = service.get_snapshot(True, True, False)
    cached = service.get_snapshot(True, True, False)
    keyed_separately = service.get_snapshot(False, True, False)

    assert fresh["cached"] is False
    assert cached["cached"] is True
    assert cached["snapshot_age_s"] == 0.0
    assert keyed_separately["cached"] is False
    assert calls == ["device/test"]

    now[0] = 106.0
    stale = service.get_snapshot(True, True, False, stale_ok=True, cache_ttl_s=4.0)
    stale_while_refreshing = service.get_snapshot(
        True,
        True,
        False,
        stale_ok=True,
        cache_ttl_s=4.0,
    )

    assert stale["cached"] is True
    assert stale["refreshing"] is False
    assert stale_while_refreshing["cached"] is True
    assert stale_while_refreshing["refreshing"] is True
    assert len(DeferredThread.created) == 1
    assert DeferredThread.created[0].started is True
    scheduled = DeferredThread.created[0].kwargs
    scheduled["target"](*scheduled["args"])


def test_forced_or_expired_snapshot_reads_fresh_data():
    now = [10.0]
    database_calls = []

    def database_factory():
        database_calls.append(True)
        return FakeDatabase(["device/test"])

    service = DeviceSnapshotService(
        database_factory,
        lambda _name, server, dev_class: ("ON", server, dev_class),
        clock=lambda: now[0],
    )

    service.get_snapshot(False, True, False)
    service.get_snapshot(False, True, False, refresh=True)
    now[0] = 20.0
    service.get_snapshot(False, True, False, cache_ttl_s=4.0)

    assert len(database_calls) == 3


@pytest.mark.parametrize("requests", [6, 33])
def test_equal_cold_snapshots_share_exactly_one_database_scan(requests):
    ready = threading.Barrier(requests + 1)
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def database_factory():
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return FakeDatabase(["device/test"])

    service = DeviceSnapshotService(database_factory, lambda *_: None)

    def read():
        ready.wait(timeout=5)
        return service.get_snapshot(False, True, False)

    with ThreadPoolExecutor(max_workers=requests) as pool:
        pending = [pool.submit(read) for _ in range(requests)]
        try:
            ready.wait(timeout=5)
            assert entered.wait(5)
            assert any(not item.done() for item in pending)
        finally:
            release.set()
        results = [item.result(timeout=5) for item in pending]

    assert len(calls) == 1
    assert all(result["devices"][0]["name"] == "device/test" for result in results)


def test_snapshot_ttl_starts_after_collection():
    now = [10.0]
    calls = []

    def database_factory():
        calls.append(True)
        now[0] += 9.0
        return FakeDatabase([])

    service = DeviceSnapshotService(database_factory, lambda *_: None, clock=lambda: now[0])
    service.get_snapshot(False, True, False)
    now[0] += 1.0
    cached = service.get_snapshot(False, True, False)
    assert cached["snapshot_age_s"] == 1.0
    assert len(calls) == 1


def test_wall_clock_jumps_do_not_affect_snapshot_age(monkeypatch):
    monotonic = [100.0]
    utc = [200_000.0]
    monkeypatch.setattr(snapshot_module.time, "monotonic", lambda: monotonic[0])
    monkeypatch.setattr(snapshot_module.time, "time", lambda: utc[0])
    service = DeviceSnapshotService(lambda: FakeDatabase([]), lambda *_: None)
    service.get_snapshot(False, True, False)

    for wall_delta, age in [(3600, 1.0), (-7200, 2.0)]:
        monotonic[0] += 1
        utc[0] += wall_delta
        assert service.get_snapshot(False, True, False)["snapshot_age_s"] == age


@pytest.mark.parametrize("error_type", [RuntimeError, TimeoutError])
def test_leader_error_reaches_followers_and_retry_starts_a_new_scan(monkeypatch, error_type):
    entered = threading.Event()
    following = threading.Event()
    release = threading.Event()
    calls = []

    class ObservedFuture(Future):
        def result(self, *args, **kwargs):
            following.set()
            return super().result(*args, **kwargs)

    def database_factory():
        calls.append(True)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
            raise error_type("database unavailable")
        return FakeDatabase([])

    monkeypatch.setattr(snapshot_module, "Future", ObservedFuture)
    service = DeviceSnapshotService(database_factory, lambda *_: None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(service.get_snapshot, False, True, False)
        try:
            assert entered.wait(5)
            follower = pool.submit(service.get_snapshot, False, True, False, refresh=True)
            assert following.wait(5)
        finally:
            release.set()
        for result in (leader, follower):
            with pytest.raises(error_type, match="database unavailable"):
                result.result(timeout=5)

    assert len(calls) == 1
    assert service.get_snapshot(False, True, False)["devices"] == []
    assert len(calls) == 2


def test_background_and_forced_refresh_share_slow_probe_and_other_key_is_independent():
    entered = threading.Event()
    release = threading.Event()
    calls = []
    threads = []

    def read_device(name, server, device_class):
        calls.append(name)
        if len(calls) == 2:
            entered.set()
            assert release.wait(5)
        return "ON", server, device_class

    def thread_factory(**kwargs):
        thread = threading.Thread(**kwargs)
        threads.append(thread)
        return thread

    service = DeviceSnapshotService(
        lambda: FakeDatabase(["device/test"]), read_device,
        thread_factory=thread_factory, follower_timeout_s=0.02,
    )
    key = (True, True, False)
    assert service.get_snapshot(*key)["cached"] is False
    assert service.schedule_refresh(key) is True
    try:
        assert entered.wait(5)
        assert service.get_snapshot(*key, stale_ok=True)["refreshing"] is True
        assert service.schedule_refresh(key) is False
        with pytest.raises(TimeoutError, match="waiting for Tango device discovery"):
            service.get_snapshot(*key, refresh=True)
        assert service.get_snapshot(False, True, False)["devices"][0]["state"] == "UNKNOWN"
        assert len(calls) == 2
    finally:
        release.set()
        threads[0].join(5)
    assert not threads[0].is_alive()
    assert service.get_snapshot(*key)["refreshing"] is False


@pytest.mark.parametrize("fail_on", ["construct", "start"])
@pytest.mark.parametrize("worker", ["refresh", "monitor"])
def test_thread_launch_failure_allows_retry(fail_on, worker):
    first = True
    threads = []

    class RejectStart:
        def start(self):
            raise RuntimeError("could not start thread")

    def thread_factory(**kwargs):
        nonlocal first
        if first:
            first = False
            if fail_on == "construct":
                raise RuntimeError("could not construct thread")
            return RejectStart()
        thread = threading.Thread(**kwargs)
        threads.append(thread)
        return thread

    service = DeviceSnapshotService(lambda: FakeDatabase([]), lambda *_: None, thread_factory=thread_factory)
    if worker == "refresh":
        key = (True, True, True)
        assert service.schedule_refresh(key) is False
        assert service.schedule_refresh(key) is True
        threads[0].join(5)
        assert not threads[0].is_alive()
        assert service.get_snapshot(*key)["cached"] is True
    else:
        with pytest.raises(RuntimeError, match="could not"):
            service.start_monitor()
        assert service.start_monitor() is True
        assert service.stop_monitor()
        assert not threads[0].is_alive()


def test_monitor_validates_then_stops_and_restarts_after_a_slow_read():
    entered = threading.Event()
    release = threading.Event()
    intervals = []

    def thread_factory(**kwargs):
        intervals.append(kwargs["args"][0])
        return threading.Thread(**kwargs)

    def database_factory():
        entered.set()
        assert release.wait(5)
        return FakeDatabase([])

    service = DeviceSnapshotService(database_factory, lambda *_: None, thread_factory=thread_factory)
    with pytest.raises(ValueError, match="finite"):
        service.start_monitor(float("nan"))
    assert not intervals
    assert service.start_monitor(0.5) is True
    try:
        assert entered.wait(5)
        assert service.start_monitor() is False
        assert service.stop_monitor(timeout_s=0.02) is False
        assert service.start_monitor() is False
    finally:
        release.set()
        assert service.stop_monitor(timeout_s=5) is True
    assert service.start_monitor() is True
    assert service.stop_monitor(timeout_s=5) is True
    assert service.stop_monitor() is True
    assert intervals == [5.0, 10.0]
