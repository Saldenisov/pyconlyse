"""USB permission to route DG645 lamp pulses, scoped to a VD2 operation."""

from collections import deque
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Event, Lock, Thread
from time import monotonic, sleep

from serial import Serial, SerialException


POLL_INTERVAL_SECONDS = 1.0
IGNITION_WAIT_SECONDS = 7.0
IGNITION_POLL_SECONDS = 0.1


class LampGateError(RuntimeError):
    """The requested lamp gate state could not be verified."""


class LampGateTransportError(LampGateError):
    """The lamp gate connection needs to be opened again."""


def _open_serial(port, **settings):
    connection = Serial(**settings)
    # The Uno resets on DTR assertion. Keep both modem lines inactive.
    connection.dtr = False
    connection.rts = False
    connection.port = port
    connection.open()
    return connection


@dataclass(frozen=True)
class LampGateState:
    glow_present: bool
    relay_requested: bool


class LampGateSession:
    def __init__(self, connection, command, *, renew_permit=True, faults=None, simmer_source=None):
        self._faults = faults
        self._simmer_source = simmer_source
        self._connection = connection
        self._command = command
        self._renew_permit = renew_permit
        self._lock = Lock()
        self._stopped = Event()
        self._fault = None
        self._illuminated = False
        self._state = self._block()
        self._monitor = Thread(target=self._poll, name="vd2-lamp-gate", daemon=True)
        self._monitor.start()

    def _block(self):
        state = self._exchange("BLOCK")
        if state.relay_requested:
            raise LampGateError("VD2 lamp relay block is unverified")
        return state

    def _exchange(self, command):
        self._next_poll_at = monotonic() + POLL_INTERVAL_SECONDS
        return self._command(self._connection, command)

    def _verify(self, state, *, keep_gap=None):
        if self._illuminated and not state.glow_present:
            # A control reply has two bits and no pin identity. Only the
            # dedicated monitor identifies the installed input and firmware.
            source = self._simmer_source() if self._simmer_source else None
            if source == "A0_MONITOR":
                raise LampGateError("VD2 A0 monitor only. Firmware blocks ARM until a simmer threshold is configured.")
            if source == "A0":
                raise LampGateError("VD2 A0 simmer signal not accepted by Arduino. Flash permit off.")
            if source == "D2":
                raise LampGateError("VD2 lamp gate lost glow: D2 readback is LOW")
            raise LampGateError("VD2 lamp gate lost glow: Arduino did not confirm simmer")
        if state.relay_requested != self._illuminated:
            if not self._illuminated:
                raise LampGateError("VD2 lamp relay is enabled during Bruit")
            detail = "" if keep_gap is None else f" (simmer present, keepalive interval {keep_gap:.3f} s)"
            raise LampGateError(f"VD2 lamp gate did not confirm relay permission{detail}")
        self._state = state

    def _read_if_due(self):
        now = monotonic()
        if now >= self._next_poll_at:
            renew = self._illuminated and self._renew_permit
            gap = now - self._next_poll_at + POLL_INTERVAL_SECONDS if renew else None
            try:
                self._verify(self._exchange("KEEP" if renew else "STATUS"), keep_gap=gap)
            except LampGateError as exc:
                self._record_fault(exc)
                raise

    def _record_fault(self, error):
        self._fault = error
        self._stopped.set()
        if not self._renew_permit:
            self._connection.close()
        if self._faults is not None:
            self._faults.append({"at": datetime.now(timezone.utc).isoformat(), "message": str(error)})

    def _poll(self):
        while not self._stopped.wait(max(0.0, self._next_poll_at - monotonic())):
            with self._lock:
                try:
                    self._read_if_due()
                except LampGateError:
                    return

    @property
    def supports_ignition(self):
        return getattr(self._connection, "supports_ignition", False)

    def _ignite_once(self):
        self._verify(self._exchange("IGNITE"))
        deadline = monotonic() + IGNITION_WAIT_SECONDS
        while monotonic() < deadline:
            state = self._exchange("IGNITION")
            self._verify(state)
            if state.glow_present:
                return
            sleep(IGNITION_POLL_SECONDS)
        raise LampGateError("Simmer ignition did not confirm a stable arc. Flash permit off.")

    def ignite_simmer(self):
        """One operator request. Never enable the flash relay or repeat IGNITE."""
        with self._lock:
            if self._fault:
                raise self._fault
            if self._illuminated or not self.supports_ignition:
                raise LampGateError("Simmer requires ignition firmware and a blocked flash permit")
            if self._state.glow_present:
                raise LampGateError("Simmer is already detected")
            try:
                self._ignite_once()
                # IGNITION reports readiness, STATUS reports the physical input.
                self._verify(self._exchange("STATUS"))
                if not self._state.glow_present:
                    raise LampGateError("Simmer was not sustained after ignition")
            except LampGateError as exc:
                self._record_fault(exc)
                raise

    def enable(self, *, allow_ignition=False):
        with self._lock:
            if self._fault:
                raise self._fault
            if not self._illuminated:
                try:
                    if allow_ignition and self.supports_ignition and not self._state.glow_present:
                        self._ignite_once()
                    self._illuminated = True
                    self._verify(self._exchange("ARM"))
                except LampGateError as exc:
                    self._record_fault(exc)
                    raise
            return self._state

    def check(self, *, refresh=False):
        with self._lock:
            if self._fault:
                raise self._fault
            if refresh:
                self._read_if_due()
            return self._state

    def close(self):
        self._stopped.set()
        self._monitor.join()
        if not self._renew_permit and self._fault:
            raise self._fault
        return self._block()


class LampGate:
    def __init__(self, port, *, serial_factory=_open_serial, keep_open=False):
        self.port = port
        self.simmer_source = None
        self._serial_factory = serial_factory
        self._keep_open = keep_open
        # A single fault survives the next manual reconnect, without polling or disk writes.
        self.faults = deque(maxlen=1)
        self._connection = None
        self._transport = None
        self._lock = Lock()

    def _open(self):
        return self._serial_factory(self.port, baudrate=115200, timeout=0.25, write_timeout=0.25)

    @staticmethod
    def _command(connection, command):
        try:
            connection.write(f"VD2-LAMP/1 {command}\n".encode("ascii"))
            response = connection.read_until(size=32)
        except LampGateTransportError as exc:
            raise LampGateTransportError(f"VD2 lamp gate {command}: {exc}") from exc
        except SerialException as exc:
            raise LampGateTransportError(f"VD2 lamp gate serial communication failed: {exc}") from exc
        fields = response.split()
        if (not response.endswith(b"\n") or len(fields) != 4
                or fields[:2] != [b"VD2-LAMP/1", command.encode("ascii")]
                or any(value not in {b"0", b"1"} for value in fields[2:])):
            raise LampGateTransportError(f"VD2 lamp gate did not acknowledge {command}")
        return LampGateState(fields[2] == b"1", fields[3] == b"1")

    def _handshake(self, connection):
        # Opening the Uno's USB serial port can reset the sketch.
        deadline = monotonic() + 3
        while True:
            started = monotonic()
            try:
                return self._command(connection, "STATUS")
            except LampGateError:
                if started + POLL_INTERVAL_SECONDS > deadline:
                    raise
                sleep(max(0.0, started + POLL_INTERVAL_SECONDS - monotonic()))

    @contextmanager
    def session(self, *, ignition_only=False):
        """Take control of the gate with lamp triggers blocked initially."""
        with self._lock:
            discard = not self._keep_open
            try:
                if self._connection is None:
                    with ExitStack() as stack:
                        connection = stack.enter_context(self._open())
                        initial = self._handshake(connection)
                        if ignition_only:
                            if not getattr(connection, "supports_ignition", False):
                                raise LampGateError("Arduino firmware does not support simmer ignition")
                            if initial.relay_requested or initial.glow_present:
                                raise LampGateError("Simmer or flash permit already active. Check Arduino status.")
                        self._connection = connection
                        self._transport = stack.pop_all()
                session = LampGateSession(
                    self._connection, self._command,
                    faults=self.faults, simmer_source=self.simmer_source,
                    renew_permit=getattr(self._connection, "requires_permit_renewal", True),
                )
                try:
                    yield session
                finally:
                    final = session.close()
                if ignition_only and not final.glow_present:
                    raise LampGateError("Simmer lost at final flash block verification")
            except LampGateTransportError:
                discard = True
                raise
            except SerialException as exc:
                discard = True
                raise LampGateTransportError(f"VD2 lamp gate serial communication failed: {exc}") from exc
            finally:
                if discard and self._transport is not None:
                    transport, self._transport = self._transport, None
                    self._connection = None
                    transport.close()

    @contextmanager
    def capture(self, *, illuminated):
        """Verify lamp permission throughout one acquisition."""
        with self.session() as session:
            if illuminated:
                session.enable()
            yield session.check
            session.check(refresh=True)
