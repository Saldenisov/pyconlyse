import ctypes
import sys
import types
from contextlib import nullcontext
from pathlib import Path

import pytest


def _install_tango_stub():
    if "tango" in sys.modules and "tango.server" in sys.modules:
        return

    tango = types.ModuleType("tango")
    server = types.ModuleType("tango.server")

    class AttrWriteType:
        READ = 0
        READ_WRITE = 1

    class DevState:
        OFF = 0
        ON = 1
        FAULT = 2
        STANDBY = 3
        MOVING = 4
        RUNNING = 5
        INIT = 6

    class DispLevel:
        OPERATOR = 0
        EXPERT = 1

    def _identity_decorator(*args, **kwargs):
        if args and callable(args[0]) and len(args) == 1 and not kwargs:
            return args[0]

        def decorator(func):
            return func

        return decorator

    def device_property(**kwargs):
        return kwargs.get("default_value")

    class Device:
        def init_device(self):
            return None

        def set_state(self, state):
            self._state = state

        def get_state(self):
            return getattr(self, "_state", DevState.OFF)

        def get_name(self):
            return getattr(self, "_name", "test/device")

        def info_stream(self, *args, **kwargs):
            return None

        def warn_stream(self, *args, **kwargs):
            return None

        def error_stream(self, *args, **kwargs):
            return None

        def debug_stream(self, *args, **kwargs):
            return None

    tango.AttrWriteType = AttrWriteType
    tango.DevFloat = float
    tango.DevState = DevState
    tango.DeviceProxy = object
    tango.DispLevel = DispLevel
    server.AttrWriteType = AttrWriteType
    server.attribute = _identity_decorator
    server.command = _identity_decorator
    server.device_property = device_property
    server.pipe = _identity_decorator
    server.Device = Device

    sys.modules["tango"] = tango
    sys.modules["tango.server"] = server


ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_install_tango_stub()

from DeviceServers.motion.owis import DS_OWIS_PS90 as owis_module
from DeviceServers.motion.owis import DS_OWIS_Aggregator as aggregator_module
from DeviceServers.motion.owis import aggregator_backends
from DeviceServers.motion.standa import DS_Standa_Motor as standa_module
from DeviceServers.motion.standa.discovery_cache import store_discovery_map


@pytest.fixture(autouse=True)
def _isolated_standa_discovery_cache(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "PYCONLYSE_STANDA_DISCOVERY_CACHE",
        str(tmp_path / "standa-discovery.json"),
    )
    monkeypatch.setenv(
        "PYCONLYSE_STANDA_TRANSPORT_LOCK",
        str(tmp_path / "standa-ximc.lock"),
    )


def _make_standa():
    device = standa_module.DS_Standa_Motor()
    device.device_id = "101"
    device.friendly_name = "Standa"
    device._state = standa_module.DevState.ON
    device._name = "standa/test"
    device._device_id_internal = 7
    device._uri = b"uri"
    device._status_check_fault = 0
    device._temperature = None
    device._power_current = 0
    device._power_voltage = 0
    device._power_status = ""
    return device


def test_standa_flipper_command_state_ignores_constant_zero_position(monkeypatch):
    device = _make_standa()
    device._name = "manip/v0/s1"
    device.unit = "state"
    device.conversion = 1250
    device._standa_handle_open = True
    device._position = 0.0
    device._transport_lock = lambda: nullcontext()
    commands = []
    monkeypatch.setattr(
        standa_module,
        "lib",
        types.SimpleNamespace(
            command_move=lambda _handle, steps, microsteps: (
                commands.append((steps, microsteps)) or standa_module.Result.Ok
            ),
            command_wait_for_stop=lambda _handle, _timeout: standa_module.Result.Ok,
        ),
    )

    assert device.move_axis_local(-1.0) == 0
    assert device.commanded_flipper_state() == "UP_BLOCKED"
    assert device._motion_target_reached(-1.0)
    device.read_position = lambda: pytest.fail("flipper must not read numeric position")
    device._refresh_motion_readback()
    assert device._position == 0.0
    assert device.move_axis_local(1.0) == 0
    assert device.commanded_flipper_state() == "DOWN_CLEAR"
    assert device._motion_target_reached(1.0)
    assert commands == [(-1250, 0), (1250, 0)]


def test_standa_failed_flipper_command_keeps_state_unknown(monkeypatch):
    device = _make_standa()
    device._name = "manip/v0/s2"
    device.unit = "state"
    device._standa_handle_open = True
    device._commanded_flipper_state = "DOWN_CLEAR"
    device._transport_lock = lambda: nullcontext()
    monkeypatch.setattr(
        standa_module,
        "lib",
        types.SimpleNamespace(command_move=lambda *_args: -1),
    )

    assert "did NOT work" in device.move_axis_local(-1.0)
    assert device.commanded_flipper_state() == "UNKNOWN"


def _make_owis():
    device = owis_module.DS_OWIS_PS90()
    device.device_id = "owis-1"
    device.friendly_name = "OWIS"
    device._state = owis_module.DevState.ON
    device._name = "owis/test"
    device._device_id_internal = 1
    device._uri = b"uri"
    device._status_check_fault = 0
    device.control_unit_id = 1
    device._delay_lines_parameters = {
        1: {"position": 0.0, "state": owis_module.DevState.ON},
        2: {"position": 0.0, "state": owis_module.DevState.ON},
    }
    return device


def test_standa_status_success_resets_fault_counter(monkeypatch):
    device = _make_standa()

    class Status(ctypes.Structure):
        _fields_ = [
            ("CurT", ctypes.c_int),
            ("Ipwr", ctypes.c_int),
            ("Upwr", ctypes.c_int),
            ("PWRSts", ctypes.c_int),
            ("GPIOFlags", ctypes.c_uint),
        ]

    monkeypatch.setattr(standa_module, "status_t", Status)
    monkeypatch.setattr(
        standa_module,
        "lib",
        types.SimpleNamespace(
            get_status=lambda _dev_id, status_ptr: _fill_standa_status(status_ptr)
        ),
    )

    device._status_check_fault = 4
    result = device.get_controller_status_local()

    assert result == 0
    assert device._status_check_fault == 0
    assert device._temperature == 24.5
    assert device._power_current == 12
    assert device._power_voltage == 3.3
    assert device._power_status == device.POWER_STATES[3]
    assert device._endpoint_state == "RIGHT"


def test_standa_endpoint_state_uses_physical_switches_not_numeric_position():
    decode = standa_module.DS_Standa_Motor._endpoint_state_from_gpio_flags

    assert decode(0x0001) == "RIGHT"
    assert decode(0x0002) == "LEFT"
    assert decode(0x0000) == "BETWEEN"
    assert decode(0x0003) == "CONFLICT"


def test_standa_usb_loss_schedules_passive_recovery_after_threshold():
    device = _make_standa()
    device.usb_status_failure_threshold = 1
    standa_module.lib = types.SimpleNamespace(get_status=lambda *_args, **_kwargs: -1)

    result = device.get_controller_status_local()

    assert "USB connection lost" in result
    assert device.get_state() == standa_module.DevState.FAULT
    assert device._device_id_internal == -1
    assert device._standa_handle_open is False
    assert device._next_fault_recovery_at > 0
    assert device.hardware_connection_state() == "DISCONNECTED"
    assert device.initialization_state() == "FAILED"


def test_standa_transient_usb_failure_does_not_fault_or_reconnect():
    device = _make_standa()
    device.usb_status_failure_threshold = 3
    device._standa_handle_open = True
    calls = []
    standa_module.lib = types.SimpleNamespace(get_status=lambda *_args, **_kwargs: -1)
    device._attempt_recover_connection = lambda: calls.append(True) or True

    result = device.get_controller_status_local()

    assert result == 0
    assert device.get_state() == standa_module.DevState.ON
    assert device._status_check_fault == 1
    assert calls == []


def test_standa_busy_shared_transport_skips_status_sample():
    device = _make_standa()
    device._standa_handle_open = True

    class BusyLock:
        def __enter__(self):
            raise standa_module.StandaTransportBusyError("held by another server")

        def __exit__(self, *_args):
            return False

    device._transport_lock = lambda: BusyLock()

    assert device.get_controller_status_local() == 0
    assert device._status_check_fault == 0
    assert device.get_state() == standa_module.DevState.ON


def test_standa_recovery_discovers_transport_without_axis_initialisation():
    device = _make_standa()
    calls = []

    def discover():
        calls.append("find")
        device._device_id_internal = 7
        device._uri = b"uri"

    device.find_device = discover
    device.turn_on_local = lambda: (_ for _ in ()).throw(
        AssertionError("recovery must not initialise or stop an axis")
    )

    assert device._attempt_recover_connection() is True
    assert calls == ["find"]
    assert device.get_state() == standa_module.DevState.STANDBY
    assert device._status_check_fault == 0
    assert device.hardware_connection_state() == "CONNECTED"
    assert device.initialization_state() == "NOT_REQUESTED"


def test_standa_explicit_turn_on_marks_axis_ready_only_after_stop_and_read():
    device = _make_standa()
    device._standa_handle_open = False
    calls = []

    device._open_verified_transport = (
        lambda uri: calls.append(("open_verified", uri)) or (9, "")
    )
    device.stop_movement_local = lambda: calls.append("stop") or 0
    device.read_position_local = lambda: calls.append("read") or 0
    device._reset_transport_recovery = lambda: None

    assert device.turn_on_local() == 0
    assert calls == [("open_verified", b"uri"), "stop", "read"]
    assert device.get_state() == standa_module.DevState.ON
    assert device.hardware_connection_state() == "READY"
    assert device.initialization_state() == "SUCCEEDED"


@pytest.mark.parametrize("transport_open", [False, True])
def test_standa_delayed_power_probe_releases_recovered_handle_before_discovery(transport_open):
    device = _make_standa()
    device._standa_handle_open = transport_open
    device.set_state(standa_module.DevState.INIT)
    calls = []
    device._close_handle_locked = lambda handle: calls.append(("close", handle)) or 0

    def discover():
        assert device._device_id_internal == -1
        assert not device._has_open_transport()
        assert calls == ([("close", 7)] if transport_open else [])
        calls.append("discover")
        device._set_passive_discovery_result(b"usb-controller")

    device.find_device = discover
    device.turn_on_local = lambda: pytest.fail("passive probe must not initialize the axis")
    assert device.probe_powered_hardware() == 0
    assert calls == ([("close", 7), "discover"] if transport_open else ["discover"])
    assert not device._has_open_transport()
    assert device._device_id_internal == 0


def test_standa_startup_initialization_leaves_discovered_axis_ready():
    device = _make_standa()
    device.initialize_on_startup = 1
    calls = []

    def initialize():
        calls.append("turn_on")
        device.set_state(standa_module.DevState.ON)
        return 0

    device.turn_on_local = initialize

    assert device._initialize_on_startup_if_requested() is True
    assert calls == ["turn_on"]
    assert device.get_state() == standa_module.DevState.ON


def test_standa_startup_initialization_satisfies_pending_power_probe():
    device = _make_standa()
    device.initialize_on_startup = 1
    device._power_probe_pending = True
    device._power_probe_due_at = 123.0
    device._last_power_probe_error = "previous failure"
    device._power_dependency_state = types.SimpleNamespace(
        configured=True,
        powered=True,
        detail="power PDU manip/V0/PDU_VO output 3",
    )

    def initialize():
        device.set_state(standa_module.DevState.ON)
        return 0

    device.turn_on_local = initialize
    device.probe_powered_hardware = lambda: (_ for _ in ()).throw(
        AssertionError("a verified startup transport must cancel the delayed probe")
    )

    assert device._initialize_on_startup_if_requested() is True
    assert device._power_probe_pending is False
    assert device._power_probe_due_at == 0.0
    assert device._last_power_probe_error == ""
    assert "startup initialisation verified" in device.power_dependency_status()

    device._run_power_dependency_probe_if_due()
    assert device.get_state() == standa_module.DevState.ON


def test_standa_startup_initialization_failure_sets_fault():
    device = _make_standa()
    device.initialize_on_startup = 1
    device.turn_on_local = lambda: "controller unavailable"

    assert device._initialize_on_startup_if_requested() is False
    assert device.get_state() == standa_module.DevState.FAULT


def test_standa_startup_initialization_marks_missing_controller_failed():
    device = _make_standa()
    device.initialize_on_startup = 1
    device._device_id_internal = -1
    calls = []
    device.turn_on_local = lambda: calls.append("turn_on") or 0

    assert device._initialize_on_startup_if_requested() is False
    assert calls == []
    assert device.get_state() == standa_module.DevState.FAULT
    assert device.hardware_connection_state() == "DISCONNECTED"
    assert device.initialization_state() == "FAILED"


def test_standa_startup_initialization_can_be_disabled_for_service():
    device = _make_standa()
    device.initialize_on_startup = 0
    calls = []
    device.turn_on_local = lambda: calls.append("turn_on") or 0

    assert device._initialize_on_startup_if_requested() is False
    assert calls == []
    assert device.get_state() == standa_module.DevState.STANDBY


def test_standa_usb_loss_during_motion_blocks_automatic_recovery():
    device = _make_standa()
    device._standa_handle_open = True
    device.usb_status_failure_threshold = 1
    device.set_state(standa_module.DevState.MOVING)
    calls = []
    standa_module.lib = types.SimpleNamespace(get_status=lambda *_args, **_kwargs: -1)
    device.find_device = lambda: calls.append("find")

    result = device.get_controller_status_local()

    assert "during motion" in result
    assert device.get_state() == standa_module.DevState.FAULT
    assert device._standa_auto_recovery_blocked is True
    assert device._next_fault_recovery_at == float("inf")
    assert device._attempt_recover_connection() is False
    assert calls == []


def test_standa_discovery_closes_probe_handle_without_turning_axis_off():
    device = _make_standa()
    device.set_state(standa_module.DevState.OFF)
    device._standa_handle_open = False
    closed = []

    def get_serial(_handle, serial_ptr):
        serial_ptr._obj.value = int(device.device_id)
        return standa_module.Result.Ok

    standa_module.lib = types.SimpleNamespace(
        set_bindy_key=lambda _path: None,
        enumerate_devices=lambda *_args: object(),
        get_device_count=lambda _enum: 1,
        get_device_name=lambda _enum, _index: b"xi-net://controller",
        open_device=lambda _uri: 7,
        get_serial_number=get_serial,
        close_device=lambda _handle: closed.append(True) or 0,
    )

    device.find_device()

    assert device._uri == b"xi-net://controller"
    assert device._device_id_internal == 0
    assert device._standa_handle_open is False
    assert closed == [True]


def test_standa_discovery_waits_long_enough_for_one_shared_host_probe():
    device = _make_standa()
    device.set_state(standa_module.DevState.OFF)
    observed_timeouts = []

    class AvailableLock:
        def __enter__(self):
            return None

        def __exit__(self, *_args):
            return False

    def transport_lock(timeout_s=None):
        observed_timeouts.append(timeout_s)
        return AvailableLock()

    device._discovery_transport_lock = transport_lock
    standa_module.lib = types.SimpleNamespace(
        set_bindy_key=lambda _path: None,
        enumerate_devices=lambda *_args: object(),
        get_device_count=lambda _enum: 0,
    )

    device.find_device()

    assert observed_timeouts == [15.0]


def test_standa_discovery_uses_enumerated_serial_and_frees_result():
    device = _make_standa()
    device.set_state(standa_module.DevState.OFF)
    freed = []
    opened = []

    def get_enumerated_serial(_enum, _index, serial_ptr):
        serial_ptr._obj.value = int(device.device_id)
        return standa_module.Result.Ok

    standa_module.lib = types.SimpleNamespace(
        enumerate_devices=lambda *_args: object(),
        get_device_count=lambda _enum: 1,
        get_device_name=lambda _enum, _index: b"xi-com:test",
        get_enumerate_device_serial=get_enumerated_serial,
        open_device=lambda _uri: opened.append(True) or 7,
        free_enumerate_devices=lambda enum: freed.append(enum) or 0,
    )

    device.find_device()

    assert device._uri == b"xi-com:test"
    assert opened == []
    assert len(freed) == 1


def test_standa_discovery_reuses_host_scan_without_probing_again():
    device = _make_standa()
    device.set_state(standa_module.DevState.OFF)
    store_discovery_map({int(device.device_id): b"xi-com:cached"})
    standa_module.lib = types.SimpleNamespace(
        enumerate_devices=lambda *_args: (_ for _ in ()).throw(
            AssertionError("a fresh host snapshot must suppress another bus probe")
        )
    )

    device.find_device()

    assert device._uri == b"xi-com:cached"
    assert device._device_id_internal == 0
    assert device._standa_handle_open is False


def test_standa_idempotent_read_resets_locks_and_retries_once():
    device = _make_standa()
    calls = []

    def read_status(*_args):
        calls.append("read")
        return (
            standa_module.Result.Error
            if calls.count("read") == 1
            else standa_module.Result.Ok
        )

    standa_module.lib = types.SimpleNamespace(
        get_status=read_status,
        reset_locks=lambda: calls.append("reset") or standa_module.Result.Ok,
    )

    result = device._read_transport_call("get_status", read_status, 7, object())

    assert result == standa_module.Result.Ok
    assert calls == ["read", "reset", "read"]
    assert device.transport_error_count() == 1
    assert device.transport_retry_success_count() == 1


def test_standa_recovery_reopens_initialized_axis_without_stop_or_move(monkeypatch):
    device = _make_standa()
    device._standa_resume_after_recovery = True
    device._uri = b"xi-com:test"
    device._last_known_uri = b"xi-com:test"
    calls = []

    device._resume_open_transport = lambda uri: calls.append(("resume", uri)) or True
    device.find_device = lambda: (_ for _ in ()).throw(
        AssertionError("known URI should be tried before full enumeration")
    )

    assert device._attempt_recover_connection() is True
    assert calls == [("resume", b"xi-com:test")]


def test_standa_motion_loss_still_blocks_safe_reopen():
    device = _make_standa()
    device._standa_resume_after_recovery = True
    device._standa_auto_recovery_blocked = True
    calls = []
    device._resume_open_transport = lambda _uri: calls.append(True) or True

    assert device._attempt_recover_connection() is False
    assert calls == []


def _fill_standa_status(status_ptr):
    status = status_ptr._obj
    status.CurT = 245
    status.Ipwr = 12
    status.Upwr = 330
    status.PWRSts = 3
    if hasattr(status, "GPIOFlags"):
        status.GPIOFlags = 0x0001
    return standa_module.Result.Ok


def test_owis_tcp_discovery_connects_without_axis_initialisation(monkeypatch):
    import owis_ps90_tcp

    device = _make_owis()
    device.transport = "tcp"
    device.controller_ip = "192.0.2.10"
    device.serial_number = 12345
    device.tcp_velocity_scale_map = "{1: 2.0}"
    device._read_power_dependency_state = lambda: (True, "test supply")
    device.check_func_allowance = lambda command: command.__name__ == "find_device"
    device.init_axis_local = lambda axis: pytest.fail(f"Unexpected axis {axis} init")
    endpoint_calls = []

    class TestTcpController:
        connected = False
        synchronized = True

        def __init__(self, *, ip, port, timeout, framed):
            assert framed
            endpoint_calls.append((ip, port, timeout))

        def connect(self):
            self.connected = True
            return True

    monkeypatch.setattr(owis_ps90_tcp, "OwisPS90TCP", TestTcpController)

    device.find_device()

    assert endpoint_calls == [("192.0.2.10", device.controller_port, device.tcp_timeout)]
    assert device.lib._controller.connected
    assert device.lib._controller.command_delay == device.tcp_command_delay
    assert device.lib._velocity_scale_for_axis(1) == 2.0
    assert device._device_id_internal == device.control_unit_id
    assert device._uri == b"12345"
    assert device.get_state() == owis_module.DevState.STANDBY
    assert device.hardware_connection_state() == "CONNECTED"
    assert device.initialization_state() == "NOT_REQUESTED"


@pytest.mark.parametrize("ip", ["192.0.2.10", ""])
def test_owis_dll_discovery_uses_the_configured_interface(monkeypatch, tmp_path, ip):
    device = _make_owis()
    device.transport = "dll"
    device.serial_number = 12345
    device.controller_ip = ip
    device.dll_path = str(tmp_path / "ps90.dll")
    Path(device.dll_path).touch()
    device._read_power_dependency_state = lambda: (True, "test supply")
    device.check_func_allowance = lambda command: command.__name__ == "find_device"
    dll_calls = []

    class TestDll:
        def PS90_SimpleConnect(self, control_unit, address):
            dll_calls.append((control_unit.value, address.value))
            return 0

        def PS90_Connect(self, *args):
            dll_calls.append(tuple(arg.value for arg in args))
            return 0

    def load_dll(path):
        assert path == str(device.dll_path)
        return TestDll()

    monkeypatch.setattr(ctypes, "WinDLL", load_dll, raising=False)

    device.find_device()

    if ip:
        assert dll_calls == [(device.control_unit_id, b"net:192.0.2.10:8777")]
    else:
        assert dll_calls == [
            (device.control_unit_id, device.interface, device.com_port, device.baudrate, 0, 0, 0, 0)
        ]
    assert device._device_id_internal == device.control_unit_id
    assert device.get_state() == owis_module.DevState.STANDBY


def test_owis_vendor_preserves_target_types_and_readback_errors():
    device = _make_owis()
    device._delay_lines_parameters[2]["pitch"] = 2.0
    read_error = 0

    class TestDll:
        def PS90_SetTargetEx(self, unit, axis, target):
            assert isinstance(unit, ctypes.c_long) and unit.value == 1
            assert isinstance(axis, ctypes.c_long) and axis.value == 2
            assert isinstance(target, ctypes.c_double) and target.value == 3.75
            return -4

        def PS90_GetPosition(self, unit, axis):
            assert isinstance(unit, ctypes.c_long) and unit.value == 1
            assert isinstance(axis, ctypes.c_long) and axis.value == 2
            return 25000

        def PS90_GetReadError(self, unit):
            assert isinstance(unit, ctypes.c_long) and unit.value == 1
            return read_error

    device.lib = TestDll()

    assert device._set_target_ex_ps90(1, 2, 3.75) == (False, "axis is in wrong state")
    assert device.read_position_axis_local(2) == 0
    assert device.get_pos(2) == 5.0

    read_error = -2
    assert device._get_pos_ex_ps90(1, 2) == (False, "communication error")


def test_owis_status_success_resets_fault_counter():
    device = _make_owis()
    status_calls = []
    position_calls = []

    device._get_serial_number_ps90 = lambda _control_unit: 12345
    device.get_status_axis_local = lambda axis: status_calls.append(axis) or 0
    device.read_position_axis_local = lambda axis: position_calls.append(axis) or 0
    device._status_check_fault = 2

    result = device.get_controller_status_local()

    assert result == 0
    assert device._status_check_fault == 0
    assert status_calls == [1, 2]
    assert position_calls == [1, 2]


def test_owis_status_failure_triggers_recovery_after_threshold():
    device = _make_owis()
    calls = []

    device._get_serial_number_ps90 = lambda _control_unit: -1
    device._attempt_recover_connection = lambda: calls.append(True) or True
    device.get_status_axis_local = lambda axis: pytest.fail(f"Unexpected axis {axis} status")
    device.read_position_axis_local = lambda axis: pytest.fail(f"Unexpected axis {axis} position read")
    device._status_check_fault = device.recovery_fault_threshold

    result = device.get_controller_status_local()

    assert result == 0
    assert calls == [True]
    assert device._status_check_fault == 0


def test_owis_recovery_probes_transport_without_axis_initialisation():
    device = _make_owis()
    calls = []
    device.recovery_connect_attempts = 1
    device.recovery_attempt_delay_seconds = 0.1
    device._disconnect_ps90 = lambda _control_unit: calls.append("disconnect") or (0, "")

    def find_device():
        calls.append("find")
        device._device_id_internal = 2

    device.find_device = find_device
    device.turn_on_local = lambda: (_ for _ in ()).throw(AssertionError("must not initialise axes"))

    assert device._attempt_recover_connection() is True
    assert calls == ["disconnect", "find"]
    assert device.get_state() == owis_module.DevState.STANDBY


def test_owis_unpowered_controller_is_off_without_connection_or_recovery():
    device = _make_owis()
    device._read_power_dependency_state = lambda: (
        False,
        "power PDU manip/V0/PDU_VO output 2",
    )
    device.find_device = lambda: (_ for _ in ()).throw(AssertionError("must not connect"))
    device._disconnect_ps90 = lambda *_args: (_ for _ in ()).throw(
        AssertionError("must not recover")
    )

    result = device.turn_on_local()

    assert "power is OFF" in result
    assert device.get_state() == owis_module.DevState.OFF
    assert "PDU_VO output 2" in device._controller_connection_status
    assert device.hardware_connection_state() == "POWER_OFF"
    assert device.initialization_state() == "NOT_REQUESTED"
    assert device._attempt_recover_connection() is False


def test_owis_reads_configured_netio_power_dependency(monkeypatch):
    device = _make_owis()
    device.power_dependency_device = "manip/V0/PDU_VO"
    device.power_dependency_output_id = 2

    class Attribute:
        def __init__(self, value):
            self.value = value

    class PduProxy:
        def set_timeout_millis(self, _timeout):
            return None

        def state(self):
            return owis_module.DevState.ON

        def read_attribute(self, name):
            return Attribute({"ids": [1, 2, 3], "states": [1, 0, 1]}[name])

    monkeypatch.setattr(owis_module, "DeviceProxy", lambda _name: PduProxy())

    powered, detail = device._read_power_dependency_state()

    assert powered is False
    assert detail == "power PDU manip/V0/PDU_VO output 2"


def test_owis_aggregator_does_not_activate_faulted_backend_during_health_check(
    monkeypatch,
):
    commands = []

    class BackendProxy:
        def set_timeout_millis(self, _timeout):
            return None

        def ping(self):
            return None

        def state(self):
            return aggregator_module.DevState.FAULT

        def command_inout(self, command):
            commands.append(command)

        def read_attribute(self, name):
            assert name == "controller_connection_status"
            return types.SimpleNamespace(
                value="OWIS controller power is OFF (power PDU manip/V0/PDU_VO output 2)"
            )

    device = types.SimpleNamespace(
        backend_three_axes_device="manip/general/DS_OWIS_PS90_IP",
        backend_timeout_ms=3000,
        device_name="OWIS Aggregator",
        info=lambda *_args, **_kwargs: None,
    )
    connections = aggregator_backends.AggregatorBackendConnections(device)
    monkeypatch.setattr(aggregator_backends, "DeviceProxy", lambda _name: BackendProxy())

    ok, reason = connections._connect_backend("three")

    assert ok is False
    assert "may be unpowered" in reason
    assert "power is OFF" in reason
    assert commands == []


def test_owis_aggregator_keeps_read_only_recovery_polling_when_off():
    allowed_states = aggregator_module.DS_OWIS_Aggregator.RULES[
        "get_controller_status"
    ]
    assert aggregator_module.DevState.OFF in allowed_states
    assert aggregator_module.DevState.STANDBY in allowed_states


def test_owis_aggregator_marks_unpowered_backend_as_hardware_power_off():
    state = {"value": aggregator_module.DevState.INIT}
    lifecycle = {}
    device = types.SimpleNamespace(
        _device_id_internal=-1,
        _uri=b"",
        _backend_connections=types.SimpleNamespace(
            refresh=lambda **_kwargs: False,
            unpowered_reason=lambda: "backend three power PDU output 2 is OFF",
        ),
        _set_off_for_unpowered_backend=lambda _reason: None,
        set_state=lambda value: state.__setitem__("value", value),
        set_hardware_lifecycle=lambda connection, initialization, detail: lifecycle.update(
            connection=connection.value,
            initialization=initialization.value,
            detail=detail,
        ),
        check_func_allowance=lambda _func: 1,
    )
    device.find_device = lambda: None

    aggregator_module.DS_OWIS_Aggregator.find_device(device)

    assert state["value"] == aggregator_module.DevState.INIT
    assert lifecycle == {
        "connection": "POWER_OFF",
        "initialization": "NOT_REQUESTED",
        "detail": "backend three power PDU output 2 is OFF",
    }


def test_owis_aggregator_treats_unpowered_backend_as_successful_status_poll():
    events = []
    device = types.SimpleNamespace(
        _backend_connections=types.SimpleNamespace(
            refresh=lambda **_kwargs: False,
            unpowered_reason=lambda: "backend three power PDU output 2 is OFF",
        ),
        set_hardware_lifecycle=lambda *args: events.append(("lifecycle", args)),
        _set_off_for_unpowered_backend=lambda reason: events.append(("off", reason)),
    )

    result = aggregator_module.DS_OWIS_Aggregator.get_controller_status_local(device)

    assert result == 0
    assert events[0][0] == "lifecycle"
    assert events[0][1][0].value == "POWER_OFF"
    assert events[0][1][1].value == "NOT_REQUESTED"
    assert events[1] == ("off", "backend three power PDU output 2 is OFF")


def test_owis_aggregator_clears_fault_diagnostics_for_expected_power_off():
    events = []
    device = types.SimpleNamespace(
        _mark_hardware_power_off=lambda message: events.append(message) or message,
    )

    message = aggregator_module.DS_OWIS_Aggregator._set_off_for_unpowered_backend(
        device, "backend 'three' is intentionally OFF"
    )

    assert message == "OWIS aggregator is OFF because backend 'three' is intentionally OFF"
    assert events == [message]


def test_owis_aggregator_logs_expected_power_off_as_information():
    logs = []
    device = types.SimpleNamespace(
        device_name="OWIS Aggregator",
        info=lambda message, *_args: logs.append(("info", message)),
        error=lambda message: logs.append(("error", message)),
    )
    connections = aggregator_backends.AggregatorBackendConnections(device)
    connections._backend_proxies["three"] = object()
    connections._backend_alive["three"] = True

    connections._mark_backend_down("three", "OWIS controller power is OFF (PDU output 2)")

    assert connections._backend_alive["three"] is False
    assert connections._backend_proxies["three"] is None
    assert logs == [
        (
            "info",
            "OWIS Aggregator: backend 'three' is down: "
            "OWIS controller power is OFF (PDU output 2)",
        )
    ]


@pytest.mark.parametrize(
    ("axis", "backend_property"),
    [(3, "backend_three_axes_device"), (4, "backend_fourth_axis_device")],
)
def test_owis_aggregator_routes_axis_after_reconnecting_backend(
    monkeypatch, axis, backend_property
):
    device = aggregator_module.DS_OWIS_Aggregator()
    device._backend_connections = aggregator_backends.AggregatorBackendConnections(device)
    device._delay_lines_parameters = {
        axis: {"position": 0.0, "state": aggregator_module.DevState.STANDBY},
    }
    device.check_func_allowance = lambda _command: 1
    device.info = lambda *_args: None
    device.error = lambda *_args: None
    opened = []
    commands = []

    class BackendProxy:
        connected = True

        def __init__(self, name):
            self.name = name

        def set_timeout_millis(self, timeout):
            assert timeout == device.backend_timeout_ms

        def ping(self):
            if not self.connected:
                raise RuntimeError("Proxy disconnected")

        def state(self):
            return aggregator_module.DevState.STANDBY

        def command_inout(self, command, argument=None):
            commands.append((self.name, command, argument))
            return 3.75 if command == "read_position_axis" else 0

    backend_names = [device.backend_three_axes_device, device.backend_fourth_axis_device]
    active = {name: BackendProxy(name) for name in backend_names}

    def new_proxy(name):
        opened.append(name)
        return active[name]

    monkeypatch.setattr(aggregator_backends, "DeviceProxy", new_proxy)
    device.find_device()
    assert device.get_state() == aggregator_module.DevState.STANDBY
    assert commands == []
    assert opened == backend_names

    selected = getattr(device, backend_property)
    active[selected].connected = False
    active[selected] = BackendProxy(selected)
    opened.clear()

    assert device.move_axis_local([axis, 4.0]) == 0
    assert device._delay_lines_parameters[axis]["state"] == aggregator_module.DevState.MOVING
    assert device.read_position_axis_local(axis) == 0
    assert device._delay_lines_parameters[axis]["position"] == 3.75
    assert opened == [selected]
    assert commands == [
        (selected, "move_axis", [float(axis), 4.0]),
        (selected, "read_position_axis", axis),
    ]


def _make_owis_delay_line_stub(monkeypatch):
    monkeypatch.setattr(ctypes, "WinDLL", lambda _path: object(), raising=False)
    module_name = "DeviceServers.motion.owis.DS_OWIS_delay_line"
    sys.modules.pop(module_name, None)
    module = __import__(module_name, fromlist=["DS_Owis_delay_line"])
    state = {"value": module.DevState.ON}
    device = types.SimpleNamespace(
        control_unit_id=1,
        _device_id_internal=2,
        keep_on=False,
        _position=0.0,
        device_name="Device owis-1 OWIS",
        set_state=lambda value: state.__setitem__("value", value),
        get_state=lambda: state["value"],
        info_stream=lambda *_args, **_kwargs: None,
    )
    device.on_off_motor = lambda on=False: module.DS_Owis_delay_line.on_off_motor(
        device, on
    )
    return module, device, state


def test_owis_delay_line_status_and_read_position_have_explicit_results(monkeypatch):
    module, device, state = _make_owis_delay_line_stub(monkeypatch)
    cls = module.DS_Owis_delay_line

    device._get_axis_state_ps90 = lambda *_args: (3, "")
    assert cls.get_controller_status_local(device) == 0
    assert state["value"] == module.DevState.ON

    device._get_axis_state_ps90 = lambda *_args: (0, "axis inactive")
    assert "not active" in cls.get_controller_status_local(device)
    assert state["value"] == module.DevState.FAULT

    device._get_pos_ex_ps90 = lambda *_args: (12.5, "")
    assert cls.read_position_local(device) == 0
    assert device._position == 12.5

    device._get_pos_ex_ps90 = lambda *_args: (False, "read failed")
    assert "read failed" in cls.read_position_local(device)


def test_owis_delay_line_power_contracts_return_zero_only_on_success(monkeypatch):
    module, device, _state = _make_owis_delay_line_stub(monkeypatch)
    cls = module.DS_Owis_delay_line

    device._motor_init_ps90 = lambda *_args: (True, "")
    device._set_target_mode_ps90 = lambda *_args: (True, "")
    device._motor_off_ps90 = lambda *_args: (True, "")
    assert cls.turn_on_local(device) == 0

    device._set_target_mode_ps90 = lambda *_args: (False, "mode failed")
    assert "mode failed" in cls.turn_on_local(device)

    device._stop_axis_ps90 = lambda *_args: (True, "")
    device._motor_off_ps90 = lambda *_args: (True, "")
    assert cls.turn_off_local(device) == 0

    device._stop_axis_ps90 = lambda *_args: (False, "stop failed")
    assert "stop failed" in cls.turn_off_local(device)


def test_owis_delay_line_motion_contracts_return_zero_only_on_success(monkeypatch):
    module, device, _state = _make_owis_delay_line_stub(monkeypatch)
    cls = module.DS_Owis_delay_line

    device._set_target_ex_ps90 = lambda *_args: (True, "")
    device._go_target_ps90 = lambda *_args: (True, "")
    assert cls.move_axis_local(device, 3.25) == 0

    device._set_target_ex_ps90 = lambda *_args: (False, "target failed")
    assert "target failed" in cls.move_axis_local(device, 3.25)

    device._stop_axis_ps90 = lambda *_args: (True, "")
    device._motor_off_ps90 = lambda *_args: (True, "")
    assert cls.stop_movement_local(device) == 0

    device._stop_axis_ps90 = lambda *_args: (False, "stop failed")
    assert "stop failed" in cls.stop_movement_local(device)


def test_owis_delay_line_write_position_propagates_move_result(monkeypatch):
    module, device, _state = _make_owis_delay_line_stub(monkeypatch)
    cls = module.DS_Owis_delay_line

    device.move_axis = lambda position: 0 if position == 1.0 else "move rejected"

    assert cls.write_position_local(device, 1.0) == 0
    assert cls.write_position_local(device, 2.0) == "move rejected"
