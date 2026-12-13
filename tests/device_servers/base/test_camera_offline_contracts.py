"""CCD attribute and command contracts with inert adapter hooks."""

from unittest.mock import Mock

import pytest


@pytest.fixture
def ccd(monkeypatch, tmp_path):
    monkeypatch.setenv("PYCONLYSE_GLOBAL_CONFIG", str(tmp_path / "unused.json"))
    from DeviceServers.base import camera

    device = object.__new__(camera.DS_CAMERA_CCD)
    device._state = camera.DevState.ON
    device.friendly_name = "Offline CCD"
    device.info = Mock()
    device.error = Mock()
    return device


@pytest.mark.parametrize(
    ("attribute", "getter", "value"),
    [
        ("camera_serial_number", "get_camera_serial_number", "TEST-047"),
        ("camera_model_name", "get_camera_model_name", "Test CCD"),
        ("exposure_min", "get_exposure_min", 0.125),
        ("exposure_max", "get_exposure_max", 312.5),
        ("gain_min", "get_gain_min", 1),
        ("gain_max", "get_gain_max", 19),
        ("width_min", "get_width_min", 16),
        ("width_max", "get_width_max", 1920),
        ("height_min", "get_height_min", 12),
        ("height_max", "get_height_max", 1080),
        ("framerate", "get_framerate", 12.5),
        ("sensor_readout_mode", "get_sensor_readout_mode", "Full sensor"),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_read_only_ccd_attribute_uses_adapter_readback(ccd, attribute, getter, value):
    read = Mock(return_value=value)
    setattr(ccd, getter, read)

    assert getattr(ccd, attribute)() == value

    read.assert_called_once_with()


@pytest.mark.parametrize(
    ("attribute", "initial", "requested", "actual"),
    [
        ("gain", 2, 8, 7),
        ("width", 320, 508, 504),
        ("height", 240, 150, 152),
        ("offsetX", 0, 7, 6),
        ("offsetY", 3, 10, 9),
        ("trigger_delay", 0.125, 0.4, 0.375),
        ("trigger_mode", 0, 3, 2),
        ("trigger_source", 2, 4, 3),
        ("trigger_type", 0, 2, 1),
        ("format_pixel", "Mono8", "Mono16", "Mono12"),
        ("binning_horizontal", 1, 3, 2),
        ("binning_vertical", 1, 6, 4),
    ],
)
def test_ccd_attribute_delegates_write_and_reports_actual_readback(
    ccd, attribute, initial, requested, actual
):
    read = Mock(side_effect=[initial, actual])
    write = Mock()
    setattr(ccd, f"get_{attribute}", read)
    setattr(ccd, f"set_{attribute}", write)

    assert getattr(ccd, attribute)() == initial
    getattr(ccd, f"write_{attribute}")(requested)
    assert getattr(ccd, attribute)() == actual

    write.assert_called_once_with(requested)
    assert read.call_count == 2


def test_gain_accessor_keeps_the_last_readback(ccd):
    ccd.get_gain = Mock(side_effect=[4, 9])

    assert ccd.gain() == ccd.ggain == 4
    assert ccd.gain() == ccd.ggain == 9


def test_ccd_frame_counts_track_independent_settings(ccd):
    ccd.n_average = 1
    ccd.n_kinetics = 1

    ccd.write_number_average(7)
    assert ccd.number_average() == 7
    assert ccd.number_kinetics() == 1

    ccd.write_number_kinetics(3)
    assert ccd.number_average() == 7
    assert ccd.number_kinetics() == 3


def test_ccd_status_attributes_report_current_grab_and_processing_state(ccd):
    ccd.grabbing_local = Mock(side_effect=[True, False])
    ccd.CG_position = {"X": 1.25, "Y": 6.5}
    ccd.orders = {"capture-1": "queued"}

    assert ccd.isgrabbing() is True
    assert ccd.isgrabbing() is False
    assert ccd.cg() == "{'X': 1.25, 'Y': 6.5}"
    assert ccd.orders_dict() == "{'capture-1': 'queued'}"


@pytest.mark.parametrize(
    ("command", "local_hook", "action"),
    [
        ("set_param_after_init", "set_param_after_init_local", "Setting parameters"),
        ("start_grabbing", "start_grabbing_local", "Starting grabbing"),
        ("stop_grabbing", "stop_grabbing_local", "Stopping grabbing"),
    ],
)
def test_ccd_command_in_off_state_leaves_adapter_untouched(
    ccd, command, local_hook, action
):
    from tango import DevState

    local = Mock()
    setattr(ccd, local_hook, local)
    ccd._state = DevState.OFF

    getattr(ccd, command)()

    local.assert_not_called()
    ccd.info.assert_not_called()
    ccd.error.assert_called_once_with(
        f"{action} for Device Offline CCD did not work, check state of the device OFF."
    )


@pytest.mark.parametrize(
    ("command", "local_hook", "start_message"),
    [
        ("set_param_after_init", "set_param_after_init_local", "Setting parameters"),
        ("stop_grabbing", "stop_grabbing_local", "Stopping grabbing"),
    ],
)
def test_ccd_rejects_error_strings_and_boolean_adapter_acknowledgments(
    ccd, command, local_hook, start_message
):
    local = Mock(side_effect=["adapter rejected request", False])
    setattr(ccd, local_hook, local)

    getattr(ccd, command)()
    ccd.error.assert_called_once_with("adapter rejected request")

    ccd.error.reset_mock()
    getattr(ccd, command)()
    ccd.error.assert_called_once_with("False")
    assert local.call_count == 2
    assert ccd.info.call_count == 2
    ccd.info.assert_called_with(f"{start_message} for Device Offline CCD.", True)


def test_ccd_without_power_on_adapter_stays_off_and_skips_configuration(ccd):
    from tango import DevState

    ccd._state = DevState.OFF
    ccd.set_param_after_init_local = Mock()

    ccd.turn_on()

    assert ccd.get_state() == DevState.OFF
    ccd.error.assert_called_once_with("None")
    ccd.set_param_after_init_local.assert_not_called()
