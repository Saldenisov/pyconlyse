"""Software-only OWIS delay-line adapter contracts."""

import ctypes
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest


@pytest.fixture
def owis(monkeypatch, tmp_path):
    monkeypatch.setenv("PYCONLYSE_GLOBAL_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=object()), raising=False)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    from DeviceServers.motion.owis import DS_OWIS_delay_line

    return DS_OWIS_delay_line


@pytest.fixture
def stage(owis):
    stage = owis.DS_Owis_delay_line()
    stage.device_id = "5"
    stage.friendly_name = "Offline OWIS"
    stage.control_unit_id = 2
    stage._device_id_internal = 5
    stage.set_state(owis.DevState.ON)
    return stage


@pytest.mark.parametrize("accepted", [True, False])
def test_define_position_preserves_the_adapter_diagnostic(stage, accepted):
    stage._set_position_ex_ps90 = Mock(return_value=(accepted, "controller diagnostic"))

    result = stage.define_position_local(-37.125)

    stage._set_position_ex_ps90.assert_called_once_with(2, 5, -37.125)
    if accepted:
        assert result == 0
    else:
        assert stage.device_name in result
        assert result.endswith("_set_position func did NOT work controller diagnostic.")


@pytest.mark.parametrize(
    ("connected", "message", "detected"),
    [
        (True, "", True),
        (False, "access react_denied  (com_port is busy)", True),
        (False, "no controller", False),
    ],
)
def test_discovery_recognizes_shared_controller_but_rejects_unavailable_transport(
    stage, connected, message, detected
):
    stage._device_id_internal = -1
    stage.interface, stage.com_port, stage.baudrate = 1, "COM-test", 115200
    stage._connect_ps90 = Mock(return_value=(connected, message))

    result = stage.find_device()

    stage._connect_ps90.assert_called_once_with(
        2, interface=1, port="COM-test", baudrate=115200
    )
    assert result == ((5, b"Device 5 Offline OWIS") if detected else (-1, b""))
    assert stage._device_id_internal == (5 if detected else -1)


@pytest.mark.parametrize(
    ("code", "state", "diagnostic"),
    [
        (1, "FAULT", "not initialized"),
        (2, "STANDBY", ""),
        (41, "FAULT", "unknown axis state 41"),
    ],
)
def test_axis_status_maps_standby_and_unrecognized_codes(
    owis, stage, code, state, diagnostic
):
    stage._get_axis_state_ps90 = Mock(return_value=(code, "sample reply"))

    result = stage.get_controller_status_local()

    stage._get_axis_state_ps90.assert_called_once_with(2, 5)
    assert stage.get_state() == getattr(owis.DevState, state)
    if diagnostic:
        assert diagnostic in result
        assert result.endswith("sample reply.")
    else:
        assert result == 0


@pytest.mark.parametrize("mother_available", [True, False])
def test_init_dispatches_parent_before_turn_on_even_if_mother_is_unavailable(
    owis, stage, monkeypatch, mother_available
):
    operations = Mock()

    def initialize_parent(device):
        assert device._mother_available is False
        operations.parent_init()
        device._mother_available = mother_available

    monkeypatch.setattr(owis.DS_MOTORIZED_MONO_AXIS, "init_device", initialize_parent)
    stage.turn_on = operations.turn_on
    stage.error = operations.error
    stage.init_device()

    expected = [call.parent_init()]
    if not mother_available:
        expected.append(
            call.error(
                f"The mother device {stage.mother_device} is not available. First start it."
            )
        )
    expected.append(call.turn_on())
    assert operations.mock_calls == expected


def test_setup_passes_calibration_velocity_and_limits_in_controller_order(stage):
    operations = Mock()
    stage.pitch = 1.75
    stage.revolution = 200
    stage.gear_ratio = 2.5
    stage.speed = 4.0
    stage.limit_min, stage.limit_max = -20.0, 30.0
    stage._set_stage_attributes_ps90 = operations.stage_attributes
    stage._set_pos_velocity_ps90 = operations.velocity
    stage._set_limit_min_ps90 = operations.limit_min
    stage._set_limit_max_ps90 = operations.limit_max
    for operation in (
        operations.stage_attributes,
        operations.velocity,
        operations.limit_min,
        operations.limit_max,
    ):
        operation.return_value = (True, "")

    stage._set_device_param()

    assert operations.mock_calls == [
        call.stage_attributes(2, 5, 1.75, 200, 2.5),
        call.velocity(2, 5, 4.0),
        call.limit_min(2, 5, -20.0),
        call.limit_max(2, 5, 30.0),
    ]


def test_init_failure_faults_before_programming_absolute_mode(owis, stage):
    stage._motor_init_ps90 = Mock(return_value=(False, "motor refused"))
    stage._set_target_mode_ps90 = Mock()

    result = stage.turn_on_local()

    stage._motor_init_ps90.assert_called_once_with(2, 5)
    stage._set_target_mode_ps90.assert_not_called()
    assert stage.get_state() == owis.DevState.FAULT
    assert "motor_init func did NOT work motor refused" in result


def test_motor_keeps_power_on_when_configured(owis, stage):
    stage.keep_on = True
    stage._motor_init_ps90 = Mock(return_value=(True, ""))
    stage._set_target_mode_ps90 = Mock(return_value=(True, ""))
    stage._motor_off_ps90 = Mock()

    assert stage.turn_on_local() == 0

    stage._set_target_mode_ps90.assert_called_once_with(2, 5, 1)
    stage._motor_off_ps90.assert_not_called()
    assert stage.get_state() == owis.DevState.ON


@pytest.mark.parametrize(
    ("motor_on", "target_started", "status", "requested"),
    [
        (False, True, "STANDBY", "motor_on func did NOT work"),
        (True, False, "ON", "did NOT start moving"),
        (True, True, "ON", ""),
    ],
)
def test_move_from_standby_energizes_before_go_and_reports_failed_commands(
    owis, stage, motor_on, target_started, status, requested
):
    stage.set_state(owis.DevState.STANDBY)
    operations = Mock()
    stage._set_target_ex_ps90 = operations.target
    stage._motor_on_ps90 = operations.motor_on
    stage._go_target_ps90 = operations.go
    operations.target.return_value = (True, "")
    operations.motor_on.return_value = (motor_on, "motor response")
    operations.go.return_value = (target_started, "go response")

    result = stage.move_axis_local(-9.75)

    expected = [call.target(2, 5, -9.75), call.motor_on(2, 5)]
    if motor_on:
        expected.append(call.go(2, 5))
    assert operations.mock_calls == expected
    assert stage.get_state() == getattr(owis.DevState, status)
    if requested:
        assert requested in result
    else:
        assert result == 0


@pytest.mark.parametrize("method", ["on_off_motor", "stop_movement_local"])
def test_failed_power_off_keeps_previous_energized_state(owis, stage, method):
    stage._motor_off_ps90 = Mock(return_value=(False, "motor still energized"))
    stage._stop_axis_ps90 = Mock(return_value=(True, ""))

    result = getattr(stage, method)()

    stage._motor_off_ps90.assert_called_once_with(2, 5)
    assert stage._stop_axis_ps90.call_count == int(method == "stop_movement_local")
    assert stage.get_state() == owis.DevState.ON
    assert "motor_off func did NOT work motor still energized" in result


def test_entry_points_only_call_inert_server_stub(owis, monkeypatch):
    argv = ["test runner"]
    monkeypatch.setattr(sys, "argv", argv)
    launch = Mock()
    monkeypatch.setattr(
        owis.DS_MOTORIZED_MONO_AXIS, "run_server", launch, raising=False
    )

    owis.main("offline-fixture")
    assert argv == ["test runner", "offline-fixture"]
    launch.assert_called_once_with()

    # run_path exercises the script guard without starting Tango or a subprocess.
    launch.reset_mock()
    runpy.run_path(str(Path(owis.__file__)), run_name="__main__")
    launch.assert_called_once_with()
