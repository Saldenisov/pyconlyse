"""Discovery and recovery for the OWIS aggregator's Tango backends."""

import time
from typing import Optional

from tango import DevState, DeviceProxy

BACKENDS = ("three", "four")


class AggregatorBackendConnections:
    """Manage backend proxies and retry timing for one aggregator."""

    def __init__(self, device):
        self._device = device
        self.clear_connections()
        self._backend_reason = dict.fromkeys(BACKENDS, "")
        self._next_recovery_attempt_ts = 0.0
        self._last_recovery_wait_log_ts = 0.0

    def clear_connections(self) -> None:
        self._backend_proxies = dict.fromkeys(BACKENDS)
        self._backend_alive = dict.fromkeys(BACKENDS, False)
        self._backend_states = dict.fromkeys(BACKENDS)

    def waiting_for_axes(self) -> bool:
        """A reachable PS90 only accepts axis reads in ON or MOVING."""
        return any(
            state in (DevState.STANDBY, DevState.RUNNING)
            for state in self._backend_states.values()
        )

    def resolve(self, backend_kind: str, *, for_poll: bool = False) -> Optional[DeviceProxy]:
        """Return a live proxy, trying immediate discovery when needed."""
        proxy = self._backend_proxies.get(backend_kind)
        # refresh() already pinged both backends for this cycle. Still get the
        # current Tango state before each read, including between axes.
        if proxy is not None and self._ping_backend(backend_kind, ping=not for_poll):
            return proxy

        self.refresh(force=True)
        return self._backend_proxies.get(backend_kind)

    def resolve_for_stop(self, backend_kind: str) -> Optional[DeviceProxy]:
        """Address only the requested backend, even if health polling dropped it."""
        name = self._backend_name(backend_kind)
        if not name:
            return None
        proxy = self._backend_proxies.get(backend_kind)
        if proxy is None:
            # A transient Stop route must not count as a successful health check.
            proxy = DeviceProxy(name)
            proxy.set_timeout_millis(int(self._device.backend_timeout_ms))
        return proxy

    def unavailable_status(self, now: float) -> str:
        """Report a failed poll and throttle reconnect countdown logs."""
        remaining = max(0.0, self._next_recovery_attempt_ts - now)
        if now - self._last_recovery_wait_log_ts >= 1.0:
            self._device.info(
                f"{self._device.device_name}: waiting {remaining:.1f}s "
                "before next reconnect attempt.",
                True,
            )
            self._last_recovery_wait_log_ts = now
        missing = [kind for kind, alive in self._backend_alive.items() if not bool(alive)]
        return (
            f"Backends unavailable ({', '.join(missing)}). "
            f"Will retry in {remaining:.1f}s."
        )

    def _backend_name(self, backend_kind: str) -> str:
        if backend_kind == "three":
            return str(self._device.backend_three_axes_device).strip()
        if backend_kind == "four":
            return str(self._device.backend_fourth_axis_device).strip()
        return ""

    def _mark_backend_down(self, backend_kind: str, reason: str = ""):
        self._backend_alive[backend_kind] = False
        self._backend_proxies[backend_kind] = None
        self._backend_states[backend_kind] = None
        previous_reason = self._backend_reason.get(backend_kind, "")
        self._backend_reason[backend_kind] = reason
        if reason and reason != previous_reason:
            message = f"{self._device.device_name}: backend '{backend_kind}' is down: {reason}"
            if "power is OFF" in reason:
                self._device.info(message, True)
            else:
                self._device.error(message)

    @staticmethod
    def _backend_connection_detail(proxy: DeviceProxy) -> str:
        try:
            return str(proxy.read_attribute("controller_connection_status").value)
        except Exception:
            return ""

    def unpowered_reason(self) -> str:
        for backend_kind, reason in self._backend_reason.items():
            if "power is OFF" in reason:
                return f"backend '{backend_kind}' is intentionally OFF: {reason}"
        return ""

    @staticmethod
    def _backend_is_ready(state: DevState) -> bool:
        return state in (DevState.ON, DevState.STANDBY, DevState.MOVING, DevState.RUNNING)

    @staticmethod
    def _check_state(proxy, kind: str, pending: Optional[set[str]], *, cached: bool):
        state = proxy.state()
        if pending is None or kind not in pending:
            return state
        if state in (DevState.ON, DevState.MOVING, DevState.RUNNING):
            return state
        if cached and state != DevState.STANDBY:
            return state
        # Only an explicit activation supplies this set. Consume the request
        # before dispatch so a lost reply can only trigger passive verification.
        pending.remove(kind)
        proxy.command_inout("ensure_on")
        return proxy.state()

    def _connect_backend(
        self, backend_kind: str, *, pending: Optional[set[str]] = None
    ) -> tuple[bool, str]:
        name = self._backend_name(backend_kind)
        if not name:
            return False, f"empty device property for backend '{backend_kind}'"
        try:
            proxy = DeviceProxy(name)
            proxy.set_timeout_millis(int(self._device.backend_timeout_ms))
            proxy.ping()
            state = self._check_state(proxy, backend_kind, pending, cached=False)
            if not self._backend_is_ready(state):
                detail = self._backend_connection_detail(proxy)
                if detail:
                    detail = f"; {detail}"
                return (
                    False,
                    f"{name} is {state}; controller may be unpowered or unreachable. "
                    f"No automatic recovery or axis initialisation was issued{detail}",
                )
            self._backend_proxies[backend_kind] = proxy
            self._backend_alive[backend_kind] = True
            self._backend_states[backend_kind] = state
            self._backend_reason[backend_kind] = ""
            self._device.info(
                f"{self._device.device_name}: connected backend '{backend_kind}' -> {name}",
                True,
            )
            return True, "ok"
        except Exception as e:
            self._backend_proxies[backend_kind] = None
            self._backend_alive[backend_kind] = False
            self._backend_states[backend_kind] = None
            return False, str(e)

    def _ping_backend(
        self, backend_kind: str, *, pending: Optional[set[str]] = None, ping: bool = True
    ) -> bool:
        proxy = self._backend_proxies.get(backend_kind)
        if proxy is None:
            return False
        try:
            if ping:
                proxy.ping()
            state = self._check_state(proxy, backend_kind, pending, cached=True)
            if not self._backend_is_ready(state):
                detail = self._backend_connection_detail(proxy)
                suffix = f"; {detail}" if detail else ""
                self._mark_backend_down(
                    backend_kind,
                    f"{self._backend_name(backend_kind)} is {state}; "
                    f"controller may be unpowered{suffix}",
                )
                return False
            self._backend_alive[backend_kind] = True
            self._backend_states[backend_kind] = state
            self._backend_reason[backend_kind] = ""
            return True
        except Exception as e:
            self._mark_backend_down(backend_kind, str(e))
            return False

    def refresh(self, force: bool = False, *, activate: bool = False) -> bool:
        """Check cached connections and retry unavailable backends when due."""
        now = time.monotonic()
        if (not force) and now < self._next_recovery_attempt_ts:
            return all(self._backend_alive.values())

        # Share the activation budget between cached and freshly opened proxies.
        pending = set(BACKENDS) if activate else None
        for backend_kind in BACKENDS:
            self._ping_backend(backend_kind, pending=pending)

        attempts = max(1, int(self._device.recovery_connect_attempts))
        attempt_delay = max(0.1, float(self._device.recovery_attempt_delay_seconds))
        for backend_kind in BACKENDS:
            if self._backend_alive.get(backend_kind):
                continue
            ok = False
            last_comment = ""
            for attempt in range(1, attempts + 1):
                ok, last_comment = self._connect_backend(backend_kind, pending=pending)
                if ok:
                    break
                if attempt < attempts:
                    time.sleep(attempt_delay)
            if not ok and last_comment != self._backend_reason.get(backend_kind, ""):
                self._backend_reason[backend_kind] = last_comment
                message = (
                    f"{self._device.device_name}: backend '{backend_kind}' connect failed: "
                    f"{last_comment}"
                )
                if "power is OFF" in last_comment:
                    self._device.info(message, True)
                else:
                    self._device.error(message)

        all_ok = all(self._backend_alive.values())
        if all_ok:
            self._next_recovery_attempt_ts = 0.0
            self._last_recovery_wait_log_ts = 0.0
            return True

        self._next_recovery_attempt_ts = now + max(
            1.0, float(self._device.reconnect_interval_seconds)
        )
        return False
