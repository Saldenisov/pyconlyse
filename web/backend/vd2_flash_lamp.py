"""Share one VD2 flash-permit relay between operator control and capture jobs."""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import json
from threading import Lock, Timer
from time import monotonic, sleep

from DeviceServers.control.vd2_lamp_gate.ethernet_gate import EthernetLampGate, PORT
from DeviceServers.control.vd2_lamp_gate.status_monitor import EthernetLampMonitor
from DeviceServers.control.vd2_lamp_gate.usb_gate import (
    LampGate, LampGateError, LampGateTransportError, POLL_INTERVAL_SECONDS,
)
from DeviceServers.instruments.dg645.vd2_timing import uses_flash_lamp


STARTUP_WAIT_SECONDS = 20
ETHERNET_CONNECT_ATTEMPTS = 3
WARM_IDLE_SECONDS = 60


class FlashLamp:
    def __init__(self, port, *, ethernet_host="", ethernet_key_file=""):
        self.transport = None
        self.target = None
        self._gate = None
        if ethernet_host:
            self.transport = "ethernet"
            self.target = f"tcp:{ethernet_host}:{PORT}"
            self._gate = EthernetLampGate(ethernet_host, ethernet_key_file)
        elif port:
            self.transport = "usb"
            self.target = f"serial:{port}"
            self._gate = LampGate(port, keep_open=True)
        self._arduino_monitor = EthernetLampMonitor(self._gate) if ethernet_host else None
        if self._arduino_monitor:
            self._gate.simmer_source = self._arduino_monitor.simmer_source
        self._arduino_state = None
        self._arduino_checked_at = None
        self._arduino_attempt_at = float("-inf")
        self._arduino_error = None
        self._lock = Lock()
        self._manual = None
        self._idle_timer = None
        self._warm_until = 0.0
        self._session = None
        self._capturing = False
        self._blocked = False
        self._error = None

    def reconnect_monitor(self):
        if self._arduino_monitor is None or not self._arduino_monitor.reconnect():
            raise LampGateTransportError("No reply from Arduino on the Ethernet monitor port")
        return self.arduino_status()

    def arduino_status(self, *, refresh=False):
        state = observed_at = error = None
        mode = "manual"
        if self._arduino_monitor is not None:
            try:
                state, observed_at = self._arduino_monitor.status(refresh=refresh)
            except LampGateTransportError as exc:
                error = str(exc)
            else:
                if state is not None:
                    mode = "automatic"
        if state is None and error is None:
            with self._lock:
                if refresh and monotonic() - self._arduino_attempt_at >= POLL_INTERVAL_SECONDS:
                    self._arduino_attempt_at = monotonic()
                    try:
                        if self._session is not None:
                            self._arduino_state = self._session.check(refresh=True)
                        elif self._arduino_monitor is not None:
                            self._arduino_state = self._gate.read_status()
                        else:
                            raise LampGateError("Arduino Ethernet gate is not configured")
                        self._arduino_checked_at = datetime.now(timezone.utc).isoformat()
                        self._arduino_error = None
                    except LampGateError as exc:
                        self._arduino_state = self._arduino_checked_at = None
                        self._arduino_error = str(exc)
                state, observed_at, error = self._arduino_state, self._arduino_checked_at, self._arduino_error
                if monotonic() - self._arduino_attempt_at > 15:
                    state = None
        faults = getattr(self._gate, "faults", None)
        readings = self._arduino_monitor.edges() if self._arduino_monitor else {}
        return {
            "last_gate_fault": faults[-1] if faults else None,
            **readings,
            "configured": bool(self.target),
            "connected": state is not None,
            "mode": mode,
            "input_d2": state.glow_present if mode == "automatic" and "simmer_input" not in readings else None,
            "simmer_confirmed": state.glow_present if state is not None else None,
            "relay_requested": state.relay_requested if state is not None else None,
            "observed_at": observed_at,
            "error": error,
        }

    def status(self):
        with self._lock:
            state = None
            error = self._error
            if self._session is not None:
                try:
                    state = self._session.check()
                except LampGateError as exc:
                    error = str(exc)
            return {
                "configured": bool(self.target),
                "transport": self.transport,
                "managed": self._capturing,
                "relay_requested": state.relay_requested if state else False if self._blocked else None,
                "glow_present": state.glow_present if state else None,
                "simmer_source": self._arduino_monitor.simmer_source() if self._arduino_monitor else None,
                "error": error,
            }

    def _release_manual(self):
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        if self._manual is None:
            return False
        stack, self._manual = self._manual, None
        self._session = None
        stack.close()
        self._blocked = True
        return True

    def release_manual(self):
        with self._lock:
            try:
                self._warm_until = 0.0
                self._release_manual()
            except LampGateError as exc:
                self._error = str(exc)
                raise

    def verify_for_preparation(self):
        """Wait for the controller to boot and verify that flash pulses are blocked."""
        deadline = monotonic() + STARTUP_WAIT_SECONDS
        while True:
            try:
                self.set_manual(False, retry_connect=False)
                return
            except LampGateTransportError as exc:
                remaining = deadline - monotonic()
                if remaining < POLL_INTERVAL_SECONDS:
                    raise LampGateError(f"No verified BLOCK within {STARTUP_WAIT_SECONDS} s: {exc}") from exc
                sleep(POLL_INTERVAL_SECONDS)

    def _take_blocked_session(self, stack, retry_connect=True):
        attempts = ETHERNET_CONNECT_ATTEMPTS if retry_connect and self.transport == "ethernet" else 1
        for attempt in range(1, attempts + 1):
            try:
                # Entering the session performs the handshake and verifies BLOCK.
                return stack.enter_context(self._gate.session())
            except LampGateTransportError:
                if attempt == attempts:
                    raise
                sleep(POLL_INTERVAL_SECONDS)

    def _release_for_reconnect(self):
        try:
            return self._release_manual()
        except LampGateError:
            # The old session has been detached. Require a fresh verified BLOCK.
            return False

    def set_manual(self, enabled, *, retry_connect=True):
        with self._lock:
            if not self._gate:
                raise LampGateError("VD2 flash lamp gate is not configured")
            if self._capturing:
                raise LampGateError("The measurement controls the flash lamp")
            self._error = None
            if not enabled:
                self._warm_until = 0.0
            try:
                if enabled and self._manual is not None:
                    try:
                        self._session.check()
                    except LampGateError:
                        # The previous permit was lost. This explicit request
                        # can acquire a new session after verifying BLOCK.
                        pass
                    else:
                        if self._idle_timer is not None:
                            self._idle_timer.cancel()
                            self._idle_timer = None
                        return
                blocked = self._release_for_reconnect()
                if not enabled and blocked:
                    return
                self._blocked = False
                with ExitStack() as stack:
                    session = self._take_blocked_session(stack, retry_connect)
                    if enabled:
                        # The operator's explicit request can ignite on commissioned firmware.
                        if getattr(session, "supports_ignition", False):
                            session.enable(allow_ignition=True)
                        else:
                            session.enable()
                        self._manual = stack.pop_all()
                        self._session = session
                self._blocked = not enabled
            except LampGateError as exc:
                self._error = str(exc)
                raise

    def warm_available(self):
        with self._lock:
            return monotonic() < self._warm_until

    def ignite_simmer(self):
        with self._lock:
            if self.transport != "ethernet" or self._arduino_monitor is None:
                raise LampGateError("Simmer ignition requires the Ethernet Arduino")
            if self._capturing or self._manual is not None or self._session is not None:
                raise LampGateError("The lamp is in use. Check measurement and flash permit.")
            monitor = self._arduino_monitor
            state, _ = monitor.status(refresh=True)
            if state is None or monitor.simmer_source() != "A0":
                raise LampGateError("Simmer requires current A0 feedback with a configured threshold")
            adc = monitor.edges().get("a0_adc")
            if state.relay_requested or state.glow_present or type(adc) is not int or not 0 <= adc < 1023:
                raise LampGateError("Check simmer, flash permit and A0 before ignition")
            self._blocked = False
            try:
                with self._gate.session(ignition_only=True) as session:
                    session.ignite_simmer()
                self._blocked = True
                self._error = None
            except LampGateError as exc:
                self._error = str(exc)
                raise

    def _expire_idle_permit(self, stack):
        with self._lock:
            if self._manual is not stack or self._idle_timer is None:
                return
            try:
                self._release_manual()
            except LampGateError as exc:
                self._error = str(exc)

    @contextmanager
    def recording(self, *, keep_warm=None):
        if not self._gate:
            yield None
            return
        with ExitStack() as stack:
            retain = False
            with self._lock:
                if self._capturing:
                    raise LampGateError("Another measurement controls the flash lamp")
                self._error = None
                session = None
                try:
                    if keep_warm is not None and self._idle_timer is not None and monotonic() < self._warm_until:
                        try:
                            self._session.check(refresh=True)
                        except LampGateError:
                            self._warm_until = 0.0
                        else:
                            session = self._session
                            stack.enter_context(self._manual)
                            self._manual = None
                            self._idle_timer.cancel()
                            self._idle_timer = None
                    if session is None:
                        self._release_for_reconnect()
                        self._blocked = False
                        session = self._take_blocked_session(stack)
                except LampGateError as exc:
                    self._error = str(exc)
                    raise
                self._session = session
                self._capturing = True
            try:
                yield session
                state = session.check(refresh=True)
                retain = bool(keep_warm and keep_warm() and state.relay_requested)
            except LampGateError as exc:
                with self._lock:
                    self._error = str(exc)
                raise
            finally:
                with self._lock:
                    try:
                        if retain:
                            retained = stack.pop_all()
                            self._manual = retained
                            self._warm_until = monotonic() + WARM_IDLE_SECONDS
                            self._idle_timer = Timer(WARM_IDLE_SECONDS, self._expire_idle_permit, (retained,))
                            self._idle_timer.daemon = True
                            self._idle_timer.start()
                        else:
                            stack.close()
                            self._blocked = True
                    except LampGateError as exc:
                        self._error = str(exc)
                        raise
                    finally:
                        if not retain:
                            self._session = None
                        self._capturing = False


def install_flash_lamp_routes(api):
    def check_flash_setup(*, simmer_only=False):
        from pump_probe_v0_api import v0_uses_dg645

        if v0_uses_dg645(api.DG645_DEVICE):
            return api.jsonify(success=False, error="DG645 is in use by Pump Probe V0"), 409
        coordinator = api.DeviceProxy(api.VD2_COORDINATOR_DEVICE)
        coordinator.set_timeout_millis(5000)
        state = json.loads(coordinator.command_inout("GetState"))
        if simmer_only and (state.get("prepared") is not True or state.get("dark_checkout") is not False
                            or state.get("phase") not in {"idle", "live"}):
            return api.jsonify(success=False, error="Start simmer only with VD2 prepared and idle or in Live"), 409
        if state.get("dark_checkout") or not state.get("prepared") or state.get("state") not in {"ON", "RUNNING"}:
            return api.jsonify(success=False, error="Flash lamp requires standard VD2 preparation"), 409
        if not uses_flash_lamp(state["time_range"]):
            return api.jsonify(success=False, error="The continuous lamp is selected above 5 µs"), 409
        return None

    @api.pump_probe_vd2_api.get("/arduino/status")
    def arduino_status():
        response = api.jsonify(success=True, **api._flash_lamp.arduino_status(
            refresh=api.request.args.get("refresh") == "1"
        ))
        response.headers["Cache-Control"] = "no-store"
        return response

    @api.pump_probe_vd2_api.get("/flash-lamp")
    def flash_lamp_status():
        return api.jsonify(success=True, **api._flash_lamp.status())

    @api.pump_probe_vd2_api.post("/arduino/simmer")
    @api._serialized_vd2_mutation
    def start_simmer():
        payload, rejected = api._mutation_payload({"action"})
        if rejected is not None:
            return rejected
        if payload != {"action": "ignite"}:
            return api.jsonify(success=False, error="Expected a single simmer ignition request"), 400
        lamp = api._flash_lamp
        if lamp.transport != "ethernet" or not api.VD2_COORDINATOR_DEVICE:
            return api.jsonify(success=False, error="VD2 coordinator and Ethernet Arduino required"), 409
        if api._protocol_hardware_phase() != "idle":
            return api.jsonify(success=False, error="The measurement controls the flash lamp"), 409
        targets = [api._target(lamp.target, command) for command in ("BLOCK", "IGNITE", "BLOCK")]
        blocked = api._approval_or_response(
            "flash_lamp.ignite_simmer", targets, payload, "vd2.simmer", {"action"},
        )
        if blocked is not None:
            return blocked
        try:
            blocked = check_flash_setup(simmer_only=True)
            if blocked is not None:
                return blocked
            lamp.ignite_simmer()
        except Exception as exc:
            return api.jsonify(success=False, error=api._control_error(exc)), 503
        return api.jsonify(success=True, simmer_confirmed=True, relay_requested=False)

    @api.pump_probe_vd2_api.post("/flash-lamp")
    @api._serialized_vd2_mutation
    def flash_lamp_control():
        payload, rejected = api._mutation_payload({"enabled"})
        if rejected is not None:
            return rejected
        enabled = payload.get("enabled")
        if type(enabled) is not bool or set(payload) != {"enabled"}:
            return api.jsonify(success=False, error="Choose enabled true or false"), 400
        if not api._flash_lamp.target:
            return api.jsonify(success=False, error="VD2 flash lamp gate is not configured"), 409
        if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving"}:
            return api.jsonify(success=False, error="The measurement controls the flash lamp"), 409
        targets = [api._target(api._flash_lamp.target, "ARM" if enabled else "BLOCK")]
        if enabled and api._flash_lamp.transport == "ethernet":
            targets.insert(0, api._target(api._flash_lamp.target, "IGNITE"))
        blocked = api._approval_or_response(
            "flash_lamp.enable" if enabled else "flash_lamp.disable",
            targets,
            payload, "vd2.flash_lamp", {"enabled"},
        )
        if blocked is not None:
            return blocked
        try:
            if enabled:
                blocked = check_flash_setup()
                if blocked is not None:
                    return blocked
            api._flash_lamp.set_manual(enabled)
        except Exception as exc:
            return api.jsonify(success=False, error=api._control_error(exc)), 503
        return api.jsonify(success=True, **api._flash_lamp.status())
