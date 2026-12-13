"""Motor adapter command contracts exercised with Tango's inert test stub."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


AXIS_PARAMETERS = {
    "wait_time": 500,
    "limit_min": -5,
    "limit_max": 10,
    "real_pos": 4,
    "preset_positions": [0, 3.5],
    "device_name": "axis-three",
    "friendly_name": "Test axis",
}


@pytest.fixture
def motor(monkeypatch, tmp_path):
    monkeypatch.setenv("PYCONLYSE_GLOBAL_CONFIG", str(tmp_path / "unused.json"))
    from DeviceServers.base import motor

    return motor


def _offline_motor(device_class, state):
    device = object.__new__(device_class)
    device._state = state
    device.friendly_name = "Offline motor"
    device.info = Mock()
    device.error = Mock()
    return device


@pytest.fixture
def mono_motor(motor):
    device = _offline_motor(motor.DS_MOTORIZED_MONO_AXIS, motor.DevState.ON)
    device.limit_min = -5.0
    device.limit_max = 10.0
    device._position = 2.25
    return device


@pytest.fixture
def multi_motor(motor):
    device = _offline_motor(motor.DS_MOTORIZED_MULTI_AXES, motor.DevState.ON)
    device._delay_lines_parameters = {
        3: {**AXIS_PARAMETERS, "position": 2.25, "state": motor.DevState.STANDBY},
    }
    return device


def test_mono_axis_init_exposes_hardware_limits_as_attribute_properties(
    motor, mono_motor, monkeypatch
):
    base_init = Mock()
    monkeypatch.setattr(motor.DS_General, "init_device", base_init)
    properties = SimpleNamespace(min_value=-100, max_value=100, unit="mm")
    mono_motor.position = SimpleNamespace(
        get_properties=Mock(return_value=properties), set_properties=Mock()
    )

    mono_motor.init_device()

    base_init.assert_called_once_with()
    mono_motor.position.get_properties.assert_called_once_with()
    mono_motor.position.set_properties.assert_called_once_with(properties)
    assert (properties.min_value, properties.max_value, properties.unit) == (
        -5.0,
        10.0,
        "mm",
    )
    assert mono_motor.get_pos() == mono_motor._prev_pos == 0.0


def test_mono_axis_attributes_read_the_cached_controller_identity(mono_motor):
    mono_motor._device_id_internal = 7
    mono_motor._power_status = "PWR_REDUCED"

    assert mono_motor.device_id_internal() == 7
    assert mono_motor.power_status() == "PWR_REDUCED"


def test_mono_axis_read_failure_returns_last_position(mono_motor):
    mono_motor.read_position_local = Mock(return_value="encoder unavailable")

    assert mono_motor.read_position() == 2.25

    mono_motor.read_position_local.assert_called_once_with()
    mono_motor.error.assert_called_once_with(
        "Could not read position of Device Offline motor: encoder unavailable"
    )


def test_mono_axis_failed_write_keeps_last_verified_position(mono_motor):
    mono_motor.write_position_local = Mock(return_value="drive rejected position")

    mono_motor.write_position("6.75")

    mono_motor.write_position_local.assert_called_once_with(6.75)
    mono_motor.error.assert_called_once_with(
        "Could not write position of Device Offline motor: drive rejected position"
    )
    assert mono_motor.get_pos() == mono_motor._prev_pos == 2.25


@pytest.mark.parametrize("adapter_result", [0, "offset rejected"])
def test_mono_axis_define_refreshes_encoder_even_after_adapter_failure(
    mono_motor, adapter_result
):
    def read_encoder():
        mono_motor._position = 4.25
        return 0

    mono_motor.define_position_local = Mock(return_value=adapter_result)
    mono_motor.read_position_local = Mock(side_effect=read_encoder)

    mono_motor.define_position(4.5)

    mono_motor.define_position_local.assert_called_once_with(4.5)
    mono_motor.read_position_local.assert_called_once_with()
    assert mono_motor.get_pos() == 4.25
    if adapter_result == 0:
        mono_motor.error.assert_not_called()
    else:
        mono_motor.error.assert_called_once_with("offset rejected")


def test_mono_absolute_move_reports_encoder_mismatch_after_adapter_acknowledgment(
    mono_motor,
):
    mono_motor.move_axis_local = Mock(return_value=0)
    mono_motor.read_position_local = Mock(return_value=0)
    mono_motor.info_stream = Mock()

    mono_motor.move_axis_abs(7.5)

    mono_motor.move_axis_local.assert_called_once_with(7.5)
    mono_motor.read_position_local.assert_called_once_with()
    assert mono_motor.get_pos() == 2.25
    mono_motor.info_stream.assert_not_called()
    mono_motor.error.assert_called_once_with(
        "Moving to 7.5 was NOT accomplished with success. Actual pos is 2.25"
    )


def test_faulted_mono_axis_denies_move_stop_and_redefinition(motor, mono_motor):
    mono_motor._state = motor.DevState.FAULT
    mono_motor.move_axis_local = Mock()
    mono_motor.stop_movement_local = Mock()
    mono_motor.define_position_local = Mock()
    mono_motor.read_position_local = Mock()

    assert "check_func_allowance" in mono_motor.move_axis(4.5)
    assert mono_motor.stop_movement() is None
    mono_motor.define_position(4.5)

    mono_motor.move_axis_local.assert_not_called()
    mono_motor.stop_movement_local.assert_not_called()
    mono_motor.define_position_local.assert_not_called()
    mono_motor.read_position_local.assert_not_called()
    assert mono_motor.get_pos() == 2.25


@pytest.mark.parametrize(
    ("configuration", "message"),
    [
        ([], "delay_lines_parameters must be a dict"),
        ({True: AXIS_PARAMETERS}, "axis ids must be integers, not booleans"),
        ({"third": AXIS_PARAMETERS}, "invalid axis id 'third'"),
        ({"03": AXIS_PARAMETERS}, "invalid axis id '03'"),
        ({3: AXIS_PARAMETERS, "3": AXIS_PARAMETERS}, "duplicate axis id 3"),
        ({3: []}, "axis 3 parameters must be a dict"),
        ({3: {"wait_time": 500}}, "axis 3 missing required fields"),
        ({3: {**AXIS_PARAMETERS, "wait_time": True}}, "wait_time must be an int"),
        ({3: {**AXIS_PARAMETERS, "limit_min": "0"}}, "limit_min must be numeric"),
        (
            {3: {**AXIS_PARAMETERS, "preset_positions": [True]}},
            "preset_positions must be a list of numbers",
        ),
        ({3: {**AXIS_PARAMETERS, "real_pos": 11}}, "real_pos is outside limits"),
    ],
)
def test_multi_axis_config_rejects_malformed_axes(motor, configuration, message):
    with pytest.raises(motor.ConfigurationError, match=message):
        motor.DS_MOTORIZED_MULTI_AXES._parse_delay_lines_parameters(configuration)


def test_multi_axis_initialization_normalizes_valid_configuration(
    motor, multi_motor, monkeypatch
):
    import json

    base_init = Mock()
    monkeypatch.setattr(motor.DS_General, "init_device", base_init)
    multi_motor.delay_lines_parameters = json.dumps({3: AXIS_PARAMETERS})

    multi_motor.init_device()

    base_init.assert_called_once_with()
    assert multi_motor._delay_lines_parameters == {
        3: {
            **AXIS_PARAMETERS,
            "limit_min": -5.0,
            "limit_max": 10.0,
            "real_pos": 4.0,
            "preset_positions": [0.0, 3.5],
            "position": 0.0,
            "state": motor.DevState.OFF,
        }
    }
    axis = multi_motor._delay_lines_parameters[3]
    assert all(type(axis[key]) is float for key in ("limit_min", "limit_max", "real_pos"))
    assert all(type(preset) is float for preset in axis["preset_positions"])
    multi_motor.error.assert_not_called()


def test_multi_axis_initialization_reports_fault_when_configuration_is_invalid(
    motor, multi_motor, monkeypatch
):
    base_init = Mock()
    monkeypatch.setattr(motor.DS_General, "init_device", base_init)
    multi_motor.set_state = Mock()
    multi_motor.delay_lines_parameters = '{"three": []}'
    previous = multi_motor._delay_lines_parameters

    multi_motor.init_device()

    base_init.assert_called_once_with()
    multi_motor.set_state.assert_called_once_with(motor.DevState.FAULT)
    error = multi_motor.error.call_args.args[0]
    assert "could not parse delay_lines_parameters from DB" in error
    assert "invalid axis id 'three'" in error
    assert multi_motor._delay_lines_parameters is previous


AXIS_COMMANDS = [
    pytest.param("init_axis", "3", 3, "initialize axis", id="initialize"),
    pytest.param("get_status_axis", "3", 3, "get status for axis", id="status"),
    pytest.param(
        "define_position_axis", ["3", 4.75], [3, 4.75], "define position for axis",
        id="define-position",
    ),
    pytest.param("read_position_axis", "3", 3, "read position for axis", id="read-position"),
    pytest.param("set_param_axis", "3", 3, "set parameters for axis", id="parameters"),
    pytest.param("turn_on_axis", "3", 3, "turn on axis", id="turn-on"),
    pytest.param("turn_off_axis", "3", 3, "turn off axis", id="turn-off"),
]


@pytest.mark.parametrize(("command", "payload", "adapter_payload", "operation"), AXIS_COMMANDS)
def test_multi_axis_commands_preserve_cached_readbacks_on_adapter_failure(
    motor, multi_motor, command, payload, adapter_payload, operation
):
    local = Mock(return_value="adapter fault")
    setattr(multi_motor, f"{command}_local", local)

    result = getattr(multi_motor, command)(payload)

    local.assert_called_once_with(adapter_payload)
    multi_motor.error.assert_called_once_with(
        f"Could not {operation} 3 of Device Offline motor: adapter fault"
    )
    expected = {
        "read_position_axis": 2.25,
        "get_status_axis": motor.DevState.STANDBY,
    }
    assert result == expected.get(command, "adapter fault")


@pytest.mark.parametrize(("command", "payload", "_adapter_payload", "_operation"), AXIS_COMMANDS)
def test_multi_axis_commands_skip_adapter_in_fault(
    motor, multi_motor, command, payload, _adapter_payload, _operation
):
    multi_motor._state = motor.DevState.FAULT
    local = Mock()
    setattr(multi_motor, f"{command}_local", local)

    result = getattr(multi_motor, command)(payload)

    local.assert_not_called()
    if command == "get_status_axis":
        assert result == motor.DevState.STANDBY
    elif command == "read_position_axis":
        assert result == 2.25
    else:
        assert "check_func_allowance" in result


@pytest.mark.parametrize(
    ("command", "payload"),
    [
        ("init_axis", 8),
        ("get_status_axis", 8),
        ("define_position_axis", [8, 2.5]),
        ("set_param_axis", 8),
        ("turn_on_axis", 8),
        ("turn_off_axis", 8),
        ("stop_axis", 8),
    ],
)
def test_multi_axis_commands_reject_unconfigured_axis(
    motor, multi_motor, command, payload
):
    local = Mock()
    setattr(multi_motor, f"{command}_local", local)

    result = getattr(multi_motor, command)(payload)

    local.assert_not_called()
    multi_motor.error.assert_called_once_with("Device Offline motor: unknown axis 8")
    if command == "get_status_axis":
        assert result == motor.DevState.FAULT
    else:
        assert result == "unknown axis 8"


@pytest.mark.parametrize(
    ("command", "payload", "message"),
    [
        ("init_axis", "third", "invalid axis id 'third'"),
        ("define_position_axis", "3 4.5", "define_position_axis expects [axis, position]"),
        ("define_position_axis", [3], "define_position_axis expects [axis, position]"),
        ("move_axis", "3 4.5", "move_axis expects [axis, position]"),
        ("move_axis", [3, "near"], "position must be numeric"),
    ],
)
def test_multi_axis_commands_reject_malformed_payload_before_adapter(
    multi_motor, command, payload, message
):
    local = Mock()
    setattr(multi_motor, f"{command}_local", local)

    assert getattr(multi_motor, command)(payload) == message

    local.assert_not_called()
    multi_motor.error.assert_called_once_with(f"Device Offline motor: {message}")


def test_multi_axis_failed_move_skips_readback(multi_motor):
    multi_motor.move_axis_local = Mock(return_value="stage rejected move")
    multi_motor.read_position_axis_local = Mock()

    assert multi_motor.move_axis([3, 7.5]) == "stage rejected move"

    multi_motor.move_axis_local.assert_called_once_with([3, 7.5])
    multi_motor.read_position_axis_local.assert_not_called()
    multi_motor.error.assert_called_once_with(
        "Could not move axis 3 of Device Offline motor: stage rejected move"
    )
    assert multi_motor._delay_lines_parameters[3]["position"] == 2.25


def test_multi_axis_stop_skips_adapter_in_fault(motor, multi_motor):
    multi_motor._state = motor.DevState.FAULT
    multi_motor.stop_axis_local = Mock()

    assert "check_func_allowance" in multi_motor.stop_axis(3)

    multi_motor.stop_axis_local.assert_not_called()


@pytest.mark.parametrize("axis_count", ["mono", "multi"])
def test_motion_completion_waits_for_in_progress_stop_and_rejects_duplicate_stop(
    motor, mono_motor, multi_motor, monkeypatch, axis_count
):
    move_entered = Event()
    stop_entered = Event()
    release_move = Event()
    release_stop = Event()
    move_waiting_for_stop = Event()

    class ObservedStopEvent(Event):
        def wait(self, timeout=10):
            move_waiting_for_stop.set()
            completed = super().wait(timeout)
            assert completed, "Completed stop did not release the motion waiter"
            return completed

    monkeypatch.setattr(motor, "Event", ObservedStopEvent)

    def complete_move(_target):
        move_entered.set()
        assert release_move.wait(timeout=10)
        return 0

    def complete_stop(*_axis):
        stop_entered.set()
        assert release_stop.wait(timeout=10)
        return 0

    if axis_count == "mono":
        device = mono_motor
        stop = device.stop_movement
        stop_args = ()
        move_target = 7.5
        read = "read_position_local"
        stop_hook = "stop_movement_local"
        device.get_controller_status = Mock()
        stopped_move_result = "Moving to 7.5 was stopped."
        stop_result = None
        duplicate_stop_result = None
    else:
        device = multi_motor
        stop = device.stop_axis
        stop_args = (3,)
        move_target = [3, 7.5]
        read = "read_position_axis_local"
        stop_hook = "stop_axis_local"
        stopped_move_result = "0"
        stop_result = "0"
        duplicate_stop_result = "Axis 3 stop is already in progress."

    device.move_axis_local = Mock(side_effect=complete_move)
    readback = Mock()
    setattr(device, read, readback)
    stop_adapter = Mock(side_effect=complete_stop)
    setattr(device, stop_hook, stop_adapter)

    with ThreadPoolExecutor(max_workers=2) as executor:
        moving = executor.submit(device.move_axis, move_target)
        try:
            assert move_entered.wait(timeout=10)
            stopping = executor.submit(stop, *stop_args)
            assert stop_entered.wait(timeout=10)
            release_move.set()
            assert move_waiting_for_stop.wait(timeout=10)
            assert not moving.done()
            readback.assert_not_called()

            assert stop(*stop_args) == duplicate_stop_result
            stop_adapter.assert_called_once_with(*stop_args)
            assert "already in progress" in device.error.call_args.args[0]
        finally:
            release_move.set()
            release_stop.set()

        assert stopping.result(timeout=10) == stop_result
        assert moving.result(timeout=10) == stopped_move_result

    readback.assert_not_called()
