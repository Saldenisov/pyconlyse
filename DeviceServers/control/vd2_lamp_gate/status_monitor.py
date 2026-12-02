"""Read-only Ethernet status stream. The relay-control socket is independent."""

from datetime import datetime, timezone
import re
from threading import Condition, Event, Thread
from time import monotonic

from .usb_gate import LampGateState, LampGateTransportError, POLL_INTERVAL_SECONDS


_REPLY = re.compile(rb"VD2-LAMP/1 (EVENT|STATUS) ([01]) ([01])\r\n")
_STALE_SECONDS = 15
_RECONNECT_SECONDS = 5


class EthernetLampMonitor:
    def __init__(self, gate):
        self._gate = gate
        self._changed = Condition()
        self._stop = Event()
        self._thread = None
        self._state = None
        self._observed_at = None
        self._requested = False
        self._replies = 0
        self._last_status = float("-inf")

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

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def _run(self):
        while not self._stop.is_set():
            try:
                with self._gate._open(monitor=True) as connection:
                    self._listen(connection)
            except LampGateTransportError:
                pass
            finally:
                with self._changed:
                    self._state = self._observed_at = None
                    self._requested = False
                    self._last_status = float("-inf")
                    self._changed.notify_all()
            self._stop.wait(_RECONNECT_SECONDS)

    def _listen(self, connection):
        last_received = monotonic()
        last_request = float("-inf")
        while not self._stop.is_set():
            now = monotonic()
            with self._changed:
                send_request = self._requested and now - last_request >= POLL_INTERVAL_SECONDS
                if send_request:
                    self._requested = False
            if send_request:
                connection.write(b"VD2-LAMP/1 STATUS\n")
                last_request = now
            reply = connection.read_until(32, allow_timeout=True)
            if reply is None:
                if monotonic() - last_received >= _STALE_SECONDS:
                    raise LampGateTransportError("Arduino status stream timed out")
                continue
            match = _REPLY.fullmatch(reply)
            if match is None:
                raise LampGateTransportError("Invalid Arduino status stream reply")
            kind, glow, permit = match.groups()
            last_received = monotonic()
            with self._changed:
                self._state = LampGateState(glow == b"1", permit == b"1")
                self._observed_at = datetime.now(timezone.utc).isoformat()
                if kind == b"STATUS":
                    self._last_status = last_received
                    self._replies += 1
                    self._requested = False
                self._changed.notify_all()
