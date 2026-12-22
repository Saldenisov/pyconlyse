"""Read-only Ethernet status stream. The relay-control socket is independent."""

from datetime import datetime, timezone
import re
from threading import Condition, Event, Thread
from time import monotonic

from .usb_gate import LampGateState, LampGateTransportError, POLL_INTERVAL_SECONDS


_REPLY = re.compile(rb"VD2-LAMP/1 (EVENT|STATUS) ([01]) ([01])"
                    rb"(?: A0 (\d{1,4}) (\d{1,4}) (\d{1,4}) ([01]))?\r\n")
_STATUS_SECONDS = 2.0
_STALE_SECONDS = 15
_RECONNECT_SECONDS = 5


class EthernetLampMonitor:
    def __init__(self, gate):
        self._gate = gate
        self._changed = Condition()
        self._stop = Event()
        self._restart = Event()
        self._generation = 0
        self._verified_generation = -1
        self._thread = None
        self._state = None
        self._observed_at = None
        self._requested = False
        self._replies = 0
        self._last_status = float("-inf")
        self._last_fall = None
        self._falls = 0
        self._analog = {}
        self._analog_falls = 0
        self._last_analog_fall = None

    def simmer_source(self):
        """Use only the current monitor connection. No I/O on the command path."""
        with self._changed:
            if self._state is None:
                return None
            if self._analog:
                return "A0" if self._analog["a0_window_configured"] else "A0_MONITOR"
            return "D2"

    def edges(self):
        with self._changed:
            if self._analog:
                return {**self._analog, "a0_falls": self._analog_falls, "last_a0_fall": self._last_analog_fall}
            return {"last_d2_fall": self._last_fall, "d2_falls": self._falls}

    def status(self, *, refresh=False):
        with self._changed:
            if self._thread is None:
                self._thread = Thread(target=self._run, name="vd2-arduino-status", daemon=True)
                self._thread.start()
            if refresh and self._state is not None and monotonic() - self._last_status >= POLL_INTERVAL_SECONDS:
                previous = self._replies
                self._requested = True
                received = self._changed.wait_for(
                    lambda: self._replies != previous or self._state is None, timeout=1.5
                )
                if not received or self._state is None:
                    raise LampGateTransportError("Arduino did not confirm the status request")
            return self._state, self._observed_at

    def reconnect(self):
        """Replace only the monitor socket and wait for its first STATUS reply."""
        with self._changed:
            expected = self._generation + 1
            self._restart.set()
            if self._thread is None or not self._thread.is_alive():
                self._thread = Thread(target=self._run, name="vd2-arduino-status", daemon=True)
                self._thread.start()
            return self._changed.wait_for(
                lambda: self._verified_generation >= expected and self._state is not None, timeout=6
            )

    def close(self):
        self._stop.set()
        self._restart.set()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def _run(self):
        while not self._stop.is_set():
            with self._changed:
                self._generation += 1
                self._restart.clear()
            try:
                with self._gate._open(monitor=True) as connection:
                    self._listen(connection)
            except LampGateTransportError:
                pass
            finally:
                with self._changed:
                    self._state = self._observed_at = None
                    self._analog = {}
                    self._requested = False
                    self._last_status = float("-inf")
                    self._changed.notify_all()
            self._restart.wait(_RECONNECT_SECONDS)

    def _listen(self, connection):
        last_received = monotonic()
        last_request = float("-inf")
        next_check = last_received + _STATUS_SECONDS
        while not self._stop.is_set() and not self._restart.is_set():
            now = monotonic()
            with self._changed:
                # One physical read per interval, irrespective of how many browsers are open.
                # This connection is the dedicated read-only monitor, never the relay socket.
                due = self._requested or now >= next_check
                send_request = due and now - last_request >= POLL_INTERVAL_SECONDS
                if send_request:
                    self._requested = False
            if send_request:
                connection.write(b"VD2-LAMP/1 STATUS\n")
                last_request = now
                next_check = now + _STATUS_SECONDS
            reply = connection.read_until(48, allow_timeout=True)
            if reply is None:
                if monotonic() - last_received >= _STALE_SECONDS:
                    raise LampGateTransportError("Arduino status stream timed out")
                continue
            match = _REPLY.fullmatch(reply)
            if match is None:
                raise LampGateTransportError("Invalid Arduino status stream reply")
            kind, glow, permit, raw, low, high, configured = match.groups()
            analog = {}
            if raw is not None:
                value, minimum, maximum = int(raw), int(low), int(high)
                if (not 0 <= minimum <= value <= maximum <= 1023
                        or (permit == b"1" and glow != b"1")
                        or (configured == b"0" and glow == b"1")):
                    raise LampGateTransportError("Invalid A0 status")
                analog = {"simmer_input":"A0", "a0_adc":value, "a0_min_adc":minimum,
                          "a0_max_adc":maximum, "a0_window_configured":configured == b"1",
                          "a0_in_range":glow == b"1" if configured == b"1" else None}
            last_received = monotonic()
            with self._changed:
                self._observed_at = datetime.now(timezone.utc).isoformat()
                if self._state and self._state.glow_present and glow == b"0":
                    if analog and self._analog:
                        self._last_analog_fall = self._observed_at
                        self._analog_falls += 1
                    elif not analog and not self._analog:
                        self._last_fall = self._observed_at
                        self._falls += 1
                self._analog = analog
                self._state = LampGateState(glow == b"1", permit == b"1")
                if kind == b"STATUS":
                    self._last_status = last_received
                    self._verified_generation = self._generation
                    self._replies += 1
                    self._requested = False
                self._changed.notify_all()
