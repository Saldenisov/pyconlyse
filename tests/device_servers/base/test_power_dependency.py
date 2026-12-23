from pathlib import Path
from types import SimpleNamespace

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(BASE_DIR))

from _test_support import general_module
from DeviceServers.base.power_dependency import read_power_dependency_state


class PowerDummy(general_module.DS_General):
    def __init__(self):
        self._state = general_module.DevState.OFF
        self._name = "test/power-dummy"
        self.archive_state = {}
        self.device_id = "power-dummy"
        self.friendly_name = "PowerDummy"
        self.always_on = 0
        self.archive_enabled = 0
        self.power_dependency_device = "manip/test/PDU"
        self.power_dependency_output_id = 2
        self.power_dependency_auto_probe = 1
        self.power_dependency_auto_turn_on = 0
        self.power_on_settle_seconds = 0.0
        self.power_dependency_poll_interval_s = 60.0
        self.power_dependency_reconnect_seconds = 5.0
        self.find_calls = 0
        self.probe_calls = 0
        self.probe_result = 0
        self.turn_on_calls = 0
        self.release_calls = 0

    @property
    def _version_(self):
        return "1.0"

    @property
    def _model_(self):
        return "power dummy"

    def register_variables_for_archive(self):
        return None

    def find_device(self):
        self.find_calls += 1
        self._device_id_internal = 1
        self._uri = b"power://dummy"

    def get_controller_status_local(self):
        return 0

    def turn_on_local(self):
        self.turn_on_calls += 1
        self.set_state(general_module.DevState.ON)
        return 0

    def turn_off_local(self):
        self.set_state(general_module.DevState.OFF)
        return 0

    def release_power_dependency_local(self):
        self.release_calls += 1

    def probe_powered_hardware(self):
        self.probe_calls += 1
        if self.probe_result != 0:
            self._device_id_internal = -1
            self._uri = b""
            return self.probe_result
        self._device_id_internal = 1
        self._uri = b"power://dummy"
        return 0


def test_power_reader_uses_only_pdu_attribute_reads():
    calls = []

    class PduProxy:
        def set_timeout_millis(self, value):
            calls.append(("timeout", value))

        def read_attribute(self, name):
            calls.append(("read", name))
            return SimpleNamespace(value={"ids": [1, 2], "states": [0, 1]}[name])

    state = read_power_dependency_state("manip/test/PDU", 2, lambda _: PduProxy())

    assert state.configured is True
    assert state.powered is True
    assert calls == [("timeout", 3000), ("read", "ids"), ("read", "states")]


def test_only_scheduled_power_up_reports_pending_during_settling(monkeypatch):
    power = general_module.PowerDependencyState(True, True, "PDU output is ON")
    for automatic, progress in ((0, "NOT_REQUESTED"), (1, "PENDING")):
        device = PowerDummy()
        device.power_dependency_auto_turn_on = automatic
        device.power_on_settle_seconds = 5
        monkeypatch.setattr(device, "_read_power_dependency_state", lambda: power)
        monkeypatch.setattr(device, "_start_power_dependency_monitor", lambda: None)
        device.init_device()
        try:
            assert device.initialization_state() == progress
            assert device.hardware_connection_state() == "CONNECTED"
            assert device._power_probe_pending == bool(automatic)
            assert device.turn_on_calls == device.probe_calls == 0
        finally:
            device.delete_device()


def test_unpowered_dependency_skips_discovery_and_active_turn_on(monkeypatch):
    device = PowerDummy()
    state = general_module.PowerDependencyState(
        True, False, "power PDU manip/test/PDU output 2 is OFF"
    )
    monkeypatch.setattr(device, "_read_power_dependency_state", lambda: state)

    device.init_device()
    device.turn_on()

    assert device.find_calls == 0
    assert device.turn_on_calls == 0
    assert device.get_state() == general_module.DevState.OFF
    assert device.release_calls == 1
    assert "intentionally skipped" in device.power_dependency_status()
    assert device.hardware_connection_state() == "POWER_OFF"
    assert device.initialization_state() == "NOT_REQUESTED"
    assert device.last_error() == ""
    assert device.fault_recovery_status() == "attempts=0; last_error="
    device.delete_device()


def test_power_restore_waits_then_runs_safe_probe_without_turn_on(monkeypatch):
    device = PowerDummy()
    off = general_module.PowerDependencyState(True, False, "PDU output is OFF")
    on = general_module.PowerDependencyState(True, True, "PDU output is ON")
    monkeypatch.setattr(device, "_read_power_dependency_state", lambda: on)

    device._power_dependency_observed = False
    device._power_dependency_state = off
    device._power_probe_pending = False
    device._power_probe_due_at = 0.0
    device._power_dependency_status = ""
    device._lifecycle_lock = __import__("threading").RLock()

    device._apply_power_dependency_state(off)
    device._apply_power_dependency_state(on)
    device._run_power_dependency_probe_if_due()

    assert device.probe_calls == 1
    assert device.turn_on_calls == 0
    assert device.get_state() == general_module.DevState.STANDBY
    assert "safe probe succeeded" in device.power_dependency_status()
    assert device.hardware_connection_state() == "CONNECTED"
    assert device.initialization_state() == "NOT_REQUESTED"


def test_power_restore_runs_turn_on_only_when_explicitly_configured(monkeypatch):
    device = PowerDummy()
    device.power_dependency_auto_turn_on = 1
    off = general_module.PowerDependencyState(True, False, "PDU output is OFF")
    on = general_module.PowerDependencyState(True, True, "PDU output is ON")
    monkeypatch.setattr(device, "_read_power_dependency_state", lambda: on)

    device._power_dependency_observed = False
    device._power_dependency_state = off
    device._power_probe_pending = False
    device._power_probe_due_at = 0.0
    device._power_dependency_status = ""
    device._lifecycle_lock = __import__("threading").RLock()

    device._apply_power_dependency_state(off)
    device._apply_power_dependency_state(on)
    device._run_power_dependency_probe_if_due()

    assert device.probe_calls == 1
    assert device.turn_on_calls == 1
    assert device.get_state() == general_module.DevState.ON
    assert "turned ON automatically" in device.power_dependency_status()
    assert device.hardware_connection_state() == "READY"
    assert device.initialization_state() == "SUCCEEDED"


def test_failed_safe_probe_retries_without_power_or_operational_commands(monkeypatch):
    device = PowerDummy()
    on = general_module.PowerDependencyState(True, True, "PDU output is ON")
    monkeypatch.setattr(device, "_read_power_dependency_state", lambda: on)
    device._power_dependency_observed = True
    device._power_dependency_state = on
    device._power_probe_pending = True
    device._power_probe_due_at = 0.0
    device._power_dependency_status = ""
    device._last_power_probe_error = ""
    device._error = ""
    device._lifecycle_lock = __import__("threading").RLock()
    device.probe_result = "USB device not ready"

    device._run_power_dependency_probe_if_due()

    assert device.probe_calls == 1
    assert device.turn_on_calls == 0
    assert device.get_state() == general_module.DevState.FAULT
    assert device.hardware_connection_state() == "DISCONNECTED"
    assert device._power_probe_pending is True
    assert device._power_probe_due_at > 0.0
    assert "safe probe failed" in device.power_dependency_status()

    device.probe_result = 0
    device._power_probe_due_at = 0.0
    device._run_power_dependency_probe_if_due()

    assert device.probe_calls == 2
    assert device.turn_on_calls == 0
    assert device.get_state() == general_module.DevState.STANDBY
    assert device.hardware_connection_state() == "CONNECTED"
    assert device.last_error() == ""


def test_unavailable_pdu_faults_once_without_hardware_access(monkeypatch):
    device = PowerDummy()
    state = general_module.PowerDependencyState(
        True, None, "cannot read power PDU manip/test/PDU output 2: timeout"
    )
    monkeypatch.setattr(device, "_read_power_dependency_state", lambda: state)

    device.init_device()

    assert device.find_calls == 0
    assert device.turn_on_calls == 0
    assert device.get_state() == general_module.DevState.FAULT
    assert "Power dependency is unavailable" in device.power_dependency_status()
    assert device.hardware_connection_state() == "POWER_STATUS_UNAVAILABLE"
    assert device.initialization_state() == "UNKNOWN"
    device.delete_device()


def _run_monitor_tick(device, monkeypatch, *, on_monitor=None):
    """Run exactly one worker tick with observable lock ownership."""
    from contextlib import contextmanager
    from threading import Event

    events = []
    stop = Event()
    waits = iter([False, True])
    monkeypatch.setattr(stop, "wait", lambda seconds: next(waits))

    @contextmanager
    def thread():
        events.append("thread")
        try:
            yield
        finally:
            events.append("release thread")

    @contextmanager
    def monitor(target):
        assert target is device
        events.append("monitor")
        if on_monitor:
            on_monitor(stop)
        try:
            yield
        finally:
            events.append("release monitor")

    @contextmanager
    def lifecycle():
        events.append("lifecycle")
        try:
            yield
        finally:
            events.append("release lifecycle")

    def observe(*, force=False, monitor_stop=None):
        assert monitor_stop is (None if force else stop)
        events.append("forced power" if force else "power")
        return general_module.PowerDependencyState(True, True, "PDU output is ON")

    def probe():
        events.append("probe")
        return 0

    def warn(message, *_):
        raise AssertionError(message)

    monkeypatch.setattr(general_module.tango, "EnsureOmniThread", thread, raising=False)
    monkeypatch.setattr(general_module.tango, "AutoTangoMonitor", monitor, raising=False)
    device._get_lifecycle_lock = lifecycle
    device._observe_power_dependency = observe
    device.probe_powered_hardware = probe
    device.info = lambda *_: None
    device.warn = warn
    device._power_probe_pending = True
    device._power_probe_due_at = 0.0
    device._power_dependency_monitor_loop(stop)
    return events


def test_worker_enters_tango_monitor_before_lifecycle_and_rechecks_supply(monkeypatch):
    device = PowerDummy()
    device.power_dependency_auto_turn_on = 1
    assert _run_monitor_tick(device, monkeypatch) == [
        "thread", "power", "monitor", "lifecycle", "forced power", "probe",
        "lifecycle", "forced power", "release lifecycle", "release lifecycle",
        "release monitor", "release thread",
    ]
    assert device.turn_on_calls == 1
    assert not device._power_probe_pending


def test_pending_worker_aborts_on_shutdown_while_waiting_for_tango(monkeypatch):
    device = PowerDummy()
    assert _run_monitor_tick(device, monkeypatch, on_monitor=lambda stop: stop.set()) == [
        "thread", "power", "monitor", "release monitor", "release thread",
    ]
    assert device.turn_on_calls == 0


def test_rescheduled_probe_does_not_skip_new_settle_deadline(monkeypatch):
    device = PowerDummy()
    events = _run_monitor_tick(
        device, monkeypatch, on_monitor=lambda _: device._schedule_power_probe(60)
    )
    assert events == [
        "thread", "power", "monitor", "lifecycle", "release lifecycle",
        "release monitor", "release thread",
    ]
    assert device._power_probe_pending
    assert device.turn_on_calls == 0


def test_late_power_loss_sample_does_not_close_replacement_session(monkeypatch):
    from contextlib import contextmanager
    from threading import Event

    for interruption in ("during read", "waiting for Tango", "newer check"):
        device = PowerDummy()
        stop = Event()
        original = general_module.PowerDependencyState(True, True, "old")
        replacement = general_module.PowerDependencyState(True, True, "replacement")
        device._power_dependency_state = original
        device._device_id_internal = 17
        device.set_state(general_module.DevState.ON)

        def read():
            if interruption == "during read":
                stop.set()
                device._power_dependency_state = replacement
            return general_module.PowerDependencyState(True, False, "old output OFF")

        @contextmanager
        def monitor(_):
            assert interruption != "during read"
            if interruption == "waiting for Tango":
                stop.set()
            device._power_dependency_state = replacement
            yield

        monkeypatch.setattr(general_module.tango, "AutoTangoMonitor", monitor, raising=False)
        device._read_power_dependency_state = read
        device._observe_power_dependency(monitor_stop=stop)
        assert device._power_dependency_state is replacement
        assert device.get_state() == general_module.DevState.ON
        assert device._device_id_internal == 17


def test_background_pdu_wait_stays_outside_monitor_but_power_loss_is_serialized(monkeypatch):
    from contextlib import contextmanager
    from threading import Event

    device = PowerDummy()
    actions = []

    @contextmanager
    def monitor(_):
        actions.append("acquire")
        yield
        actions.append("release")

    def read():
        actions.append("read")
        return general_module.PowerDependencyState(True, False, "old output OFF")

    monkeypatch.setattr(general_module.tango, "AutoTangoMonitor", monitor, raising=False)
    device._read_power_dependency_state = read
    device._handle_power_dependency_off = lambda detail: actions.append("cleanup")
    device._observe_power_dependency(monitor_stop=Event())
    assert actions == ["read", "acquire", "cleanup", "release"]
