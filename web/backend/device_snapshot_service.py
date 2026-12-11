"""Import-inert read-only device discovery and snapshot cache service."""

import logging
import math
import threading
import time
from concurrent.futures import Future
from typing import Callable


logger = logging.getLogger(__name__)


class DeviceSnapshotService:
    """Build and cache read-only Tango device-list snapshots.

    Tango construction and per-device proxy/retry behavior are injected by the
    HTTP layer. Importing this module therefore performs no Tango, Flask, or
    background-thread work.
    """

    def __init__(
        self,
        database_factory: Callable[[], object],
        read_device_snapshot: Callable[[str, object, object], tuple[str, object, object]],
        *,
        clock: Callable[[], float] | None = None,
        thread_factory: Callable[..., threading.Thread] = threading.Thread,
        follower_timeout_s: float = 2.0,
    ):
        self._database_factory = database_factory
        self._read_device_snapshot = read_device_snapshot
        self._clock = time.monotonic if clock is None else clock
        self._thread_factory = thread_factory
        self._follower_timeout_s = follower_timeout_s
        self._cache = {}
        self._cache_lock = threading.Lock()
        self._inflight = {}
        self._monitor = None
        self._monitor_lock = threading.Lock()

    def collect(self, probe_state, include_dserver, include_admin):
        """Read one coherent device snapshot without retaining a Tango client."""
        database = self._database_factory()
        device_list = []
        for raw_device_name in database.get_device_exported("*"):
            device_name = str(raw_device_name)
            lower_name = device_name.lower()
            if not include_dserver and lower_name.startswith("dserver/"):
                continue
            if not include_admin and lower_name.startswith("tango/admin/"):
                continue

            server_name = None
            dev_class = None
            state = "UNKNOWN"
            available = True
            try:
                info = database.get_device_info(device_name)
                server_name = getattr(info, "ds_full_name", None) or getattr(info, "server", None)
                dev_class = getattr(info, "class_name", None)
            except Exception:
                pass

            if probe_state:
                try:
                    state, server_name, dev_class = self._read_device_snapshot(
                        device_name,
                        server_name,
                        dev_class,
                    )
                except Exception:
                    available = False

            device_list.append(
                {
                    "name": device_name,
                    "state": state,
                    "server": server_name,
                    "class": dev_class,
                    "available": available,
                }
            )

        device_list.sort(key=lambda item: str(item.get("name", "")))
        return device_list

    def _reserve_refresh(self, cache_key):
        """Find or create the shared future with the cache lock held."""
        pending = self._inflight.get(cache_key)
        if pending is not None:
            return pending, False
        pending = self._inflight[cache_key] = Future()
        return pending, True

    def _release_refresh(self, cache_key, pending):
        with self._cache_lock:
            if self._inflight.get(cache_key) is pending:
                del self._inflight[cache_key]

    def _run_refresh(self, cache_key, pending):
        try:
            devices = self.collect(*cache_key)
            completed = self._clock()
            with self._cache_lock:
                self._cache[cache_key] = {"ts": completed, "devices": devices}
            pending.set_result(devices)
        except BaseException as error:
            pending.set_exception(error)
            raise
        finally:
            self._release_refresh(cache_key, pending)

    def _await_refresh(self, cache_key, pending, leader):
        if leader:
            self._run_refresh(cache_key, pending)
        try:
            return pending.result(timeout=self._follower_timeout_s)
        except TimeoutError:
            if pending.done():
                return pending.result()
            raise TimeoutError("Timed out waiting for Tango device discovery") from None

    def refresh(self, cache_key):
        """Refresh one key or wait for the refresh already in flight."""
        with self._cache_lock:
            pending, leader = self._reserve_refresh(cache_key)
        self._await_refresh(cache_key, pending, leader)

    def _background_refresh(self, cache_key, pending):
        try:
            self._run_refresh(cache_key, pending)
        except Exception:
            logger.warning("Tango device snapshot refresh failed for %s", cache_key, exc_info=True)

    def schedule_refresh(self, cache_key):
        """Start at most one daemon refresh for one cache key."""
        with self._cache_lock:
            pending, leader = self._reserve_refresh(cache_key)
        if not leader:
            return False

        try:
            thread = self._thread_factory(
                target=self._background_refresh,
                args=(cache_key, pending),
                name=f"tango-device-snapshot-{cache_key[0]}",
                daemon=True,
            )
            thread.start()
        except BaseException as error:
            pending.set_exception(error)
            self._release_refresh(cache_key, pending)
            if not isinstance(error, Exception):
                raise
            logger.warning("Could not start Tango device snapshot refresh for %s", cache_key, exc_info=True)
            return False
        return True

    def get_snapshot(
        self,
        probe_state,
        include_dserver,
        include_admin,
        *,
        refresh=False,
        stale_ok=False,
        cache_ttl_s=4.0,
        schedule_refresh=None,
    ):
        """Return a fresh or cached snapshot with established response metadata."""
        cache_key = (probe_state, include_dserver, include_admin)
        with self._cache_lock:
            cached_entry = self._cache.get(cache_key)
            age = max(0.0, self._clock() - cached_entry["ts"]) if cached_entry else None
            is_cached = (
                not refresh and cached_entry is not None
                and (stale_ok or age <= max(cache_ttl_s, 0.0))
            )
            if is_cached:
                refreshing = cache_key in self._inflight
            else:
                pending, leader = self._reserve_refresh(cache_key)

        if is_cached:
            if stale_ok and not refreshing:
                (schedule_refresh or self.schedule_refresh)(cache_key)
            return {
                "devices": cached_entry["devices"],
                "cached": True,
                "probe_state": probe_state,
                "snapshot_age_s": round(age, 3),
                "refreshing": refreshing,
            }

        return {
            "devices": self._await_refresh(cache_key, pending, leader),
            "cached": False,
            "probe_state": probe_state,
        }

    def start_monitor(self, interval_s=10.0):
        """Start the snapshot warmer if no previous worker is still alive."""
        interval = float(interval_s)
        if not math.isfinite(interval):
            raise ValueError("Tango device snapshot monitor interval must be finite")
        interval = max(5.0, interval)

        with self._monitor_lock:
            if self._monitor is not None and self._monitor[0].is_alive():
                return False
            stop = threading.Event()
            thread = self._thread_factory(
                target=self._warm_snapshot,
                args=(interval, stop),
                name="tango-device-snapshot-monitor",
                daemon=True,
            )
            thread.start()
            self._monitor = (thread, stop)
        return True

    def _warm_snapshot(self, interval, stop):
        while not stop.is_set():
            try:
                self.refresh((True, True, True))
            except Exception:
                logger.warning("Tango device snapshot monitor refresh failed", exc_info=True)
            stop.wait(interval)

    def stop_monitor(self, timeout_s=2.0):
        """Signal the warmer and wait a bounded time for its current read."""
        timeout = float(timeout_s)
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Tango device snapshot monitor timeout must be finite and nonnegative")
        with self._monitor_lock:
            monitor = self._monitor
            if monitor is None:
                return True
            thread, stop = monitor
            stop.set()
        thread.join(timeout)
        if thread.is_alive():
            logger.warning("Tango device snapshot monitor is still finishing its current read")
            return False
        with self._monitor_lock:
            if self._monitor is monitor:
                self._monitor = None
        return True
