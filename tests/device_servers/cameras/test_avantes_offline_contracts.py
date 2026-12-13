from collections import deque
from itertools import repeat
import sys
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock, call

import numpy as np
import pytest

from tests.device_servers.base._driver_stubs import avantes_imports


@pytest.fixture
def avantes(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setenv("PYCONLYSE_GLOBAL_CONFIG", str(tmp_path / "unused.json"))
    with avantes_imports():
        from DeviceServers.cameras.avantes import DS_AVANTES_CCD

    return DS_AVANTES_CCD


@pytest.fixture
def device(avantes):
    result = object.__new__(avantes.DS_AVANTES_CCD)
    result._state = avantes.DevState.OFF
    result._lifecycle_lock = RLock()
    result.device_id = "TEST-AVS"
    result.friendly_name = "Spectral camera"
    result.camera = None
    result.record = None
    result.width = 3
    result.height_value = 1
    result.gain_value = 2
    result.n_gains_max = 4
    result.n_kinetics = 2
    result.n_average = 5
    result.status_real = 0
    result.abort = True
    result.archive_state = {}
    result.data_deque = deque()
    result.time_stamp_deque = deque()
    result.orders = {}
    result.info = Mock()
    result.error = Mock()
    return result


def test_camera_identity_and_fixed_geometry(device):
    device._GetHeadModel = Mock(
        side_effect=lambda: setattr(device, "head_name", "Test CCD")
    )
    device.set_camera_friendly_name(42)
    assert device.get_camera_friendly_name() == "42"
    assert device.get_camera_serial_number() == "TEST-AVS"
    assert device.get_camera_model_name() == "Test CCD"
    device._GetHeadModel.assert_called_once_with()

    device.set_gain(99)
    device.set_width(19)
    device.set_height(15)
    assert (device.get_gain_min(), device.get_gain(), device.get_gain_max()) == (0, 2, 4)
    assert (device.get_width_min(), device.get_width(), device.get_width_max()) == (3, 3, 3)
    assert (device.get_height_min(), device.get_height(), device.get_height_max()) == (1, 1, 1)

    device.set_offsetX(4)
    device.set_offsetY(5)
    device.set_format_pixel("Mono8")
    device.set_binning_horizontal(2)
    device.set_binning_vertical(3)
    assert (device.get_offsetX(), device.get_offsetY()) == (-1, -1)
    assert (device.get_binning_horizontal(), device.get_binning_vertical()) == (-1, -1)
    assert device.get_format_pixel() == device.get_sensor_readout_mode() == "None"
    assert device.get_framerate() == -1


def test_acquisition_attributes_store_configuration_without_sdk(device):
    device.write_number_kinetics(3)
    device.set_exposure_time(25.5)
    device.set_trigger_delay(0.125)
    device.set_trigger_mode(1)
    device.set_trigger_source(2)
    device.set_trigger_type(3)

    assert device.number_kinetics() == 3
    assert device.get_exposure_time() == 25.5
    assert (device.get_exposure_min(), device.get_exposure_max()) == (0.00001, 1)
    assert device.get_trigger_delay() == 0.125
    assert (device.get_trigger_mode(), device.get_trigger_source(), device.get_trigger_type()) == (1, 2, 3)


def test_connect_error_preserves_off_state_and_reports_reason(device, avantes):
    failure = avantes.AvantesError("no synthetic handle")
    device.record = SimpleNamespace(connect=Mock(side_effect=failure))

    assert device.turn_on_local() == "no synthetic handle"
    assert device.camera is None
    assert device.get_state() == avantes.DevState.OFF
    device.error.assert_called_once_with(failure)


def test_metadata_failure_keeps_handle_available_for_explicit_cleanup(device, avantes):
    failure = avantes.AvantesError("wavelength query failed")
    camera = SimpleNamespace(
        use_high_res_adc=Mock(),
        get_lambda=Mock(side_effect=failure),
        get_num_pixels=Mock(),
        disconnect=Mock(),
    )
    device.record = SimpleNamespace(connect=Mock(return_value=camera))

    assert device.turn_on_local() == "wavelength query failed"
    assert device.get_state() == avantes.DevState.OFF
    assert device.camera is camera
    camera.use_high_res_adc.assert_called_once_with(True)
    camera.get_num_pixels.assert_not_called()
    device.error.assert_called_once_with(failure)

    assert device.turn_off_local() == 0
    camera.disconnect.assert_called_once_with()
    assert device.camera is None


def test_disconnect_stops_grabbing_before_sdk_and_can_retry(device, avantes):
    device.set_state(avantes.DevState.ON)
    device.abort = False
    device.status_real = 1
    failure = avantes.AvantesError("busy transport")

    def disconnect():
        assert device.abort is True

    camera = SimpleNamespace(disconnect=Mock(side_effect=[failure, None]))
    device.camera = camera

    assert device.turn_off_local() == "busy transport"
    assert device.abort is True
    assert device.camera is camera
    assert device.get_state() == avantes.DevState.ON
    device.error.assert_called_once_with(failure)

    camera.disconnect.side_effect = disconnect
    assert device.turn_off_local() == 0
    assert camera.disconnect.call_count == 2
    assert device.camera is None
    assert device.get_state() == avantes.DevState.OFF
    device.info.assert_called_once_with("Device TEST-AVS Spectral camera was Closed.", True)


def test_initialization_applies_all_controls_and_expands_singleton_lists(device, avantes):
    device.set_state(avantes.DevState.ON)
    device.camera = object()
    device.abort = False
    device.status_real = 1
    device.parameters = {
        "Acquisition_Controls": {
            "TriggerMode": (1,),
            "TriggerSource": [2],
            "TriggerType": 3,
            "IntegrationTime": 75.5,
            "IntegrationDelay": 0.25,
            "BGLevel": 17,
        },
    }

    assert device.set_param_after_init_local() == 0
    assert device.abort is True
    assert (device.get_trigger_mode(), device.get_trigger_source(), device.get_trigger_type()) == (1, 2, 3)
    assert device.get_exposure_time() == 75.5
    assert device.get_trigger_delay() == 0.25
    assert device.BG_level_value == 17


def test_initialization_reports_first_rejected_control(device, avantes):
    device.set_state(avantes.DevState.ON)
    device.parameters = {
        "Acquisition_Controls": {"IntegrationTime": 40, "TriggerMode": 1},
    }
    device._SetIntegrationTime = Mock(return_value="unsupported time")
    device._SetTriggerMode = Mock()

    assert device.set_param_after_init_local() == (
        'Error appeared: unsupported time when setting parameter "IntegrationTime" '
        "for camera Device TEST-AVS Spectral camera."
    )
    device._SetIntegrationTime.assert_called_once_with(40)
    device._SetTriggerMode.assert_not_called()

    device.set_state(avantes.DevState.OFF)
    assert device.set_param_after_init_local() == "Device TEST-AVS Spectral camera state is OFF."
    assert device._SetIntegrationTime.call_count == 1


def test_image_read_restarts_aborted_acquisition_once(device, avantes, monkeypatch):
    worker = SimpleNamespace(start=Mock())
    thread = Mock(return_value=worker)
    monkeypatch.setattr(avantes, "Thread", thread)
    device.set_state(avantes.DevState.ON)
    device.camera = object()

    device.get_image()
    assert device.abort is False
    assert device.grabbing_thread is worker
    thread.assert_called_once_with(target=device.wait, args=[device.timeoutt])
    worker.start.assert_called_once_with()

    device.status_real = 1
    device.get_image()
    assert device.start_grabbing_local() == 0
    worker.start.assert_called_once_with()


@pytest.fixture
def measuring_device(device, avantes, monkeypatch):
    device.abort = False
    device.set_exposure_time(23.75)
    device.set_trigger_mode(1)
    device.set_trigger_source(2)
    device.set_trigger_type(3)
    camera = Mock(
        spec_set=[
            "MeasConfigType",
            "TriggerType",
            "prepare_measure",
            "measure",
            "poll_scan",
            "get_data",
        ]
    )
    camera.MeasConfigType.side_effect = SimpleNamespace
    camera.TriggerType.side_effect = SimpleNamespace
    camera.poll_scan.return_value = True
    device.camera = camera
    monkeypatch.setattr(avantes, "sleep", Mock())
    return device


def test_wait_stacks_kinetics_and_dispatches_each_spectrum(measuring_device, avantes):
    device = measuring_device
    camera = device.camera
    camera.poll_scan.side_effect = [False, True]
    spectrum = np.array([3, 8, 11, 42, 59, 61], dtype=np.int16)

    def complete_measurement():
        assert device.grabbing
        device.stop_grabbing_local()
        return 42, spectrum

    camera.get_data.side_effect = complete_measurement

    device.wait()

    expected_cfg = SimpleNamespace(
        m_StopPixel=2,
        m_IntegrationTime=23,
        m_NrAverages=5,
        m_Trigger=SimpleNamespace(m_Mode=1, m_Source=2, m_SourceType=3),
    )
    assert camera.mock_calls == [
        call.MeasConfigType(),
        call.TriggerType(),
        call.prepare_measure(expected_cfg),
        call.measure(2),
        call.poll_scan(),
        call.poll_scan(),
        call.get_data(),
    ]
    avantes.sleep.assert_called_once_with(0.001)
    np.testing.assert_array_equal(device.last_image, [[3, 8, 11], [42, 59, 61]])
    np.testing.assert_array_equal(list(device.data_deque), device.last_image)
    assert len(device.time_stamp_deque) == 2
    assert not device.grabbing
    assert device.status_real == 0
    device.error.assert_not_called()


@pytest.mark.parametrize("poll_completes", [False, True], ids=["deadline", "non-array"])
def test_failed_measurement_dispatches_zero_spectra(measuring_device, avantes, poll_completes):
    device = measuring_device
    camera = device.camera
    camera.poll_scan.side_effect = repeat(poll_completes, 1 if poll_completes else 10_001)
    camera.get_data.return_value = (42, [12, 13, 14])

    def report_error(message):
        assert message == "Did not measure, just sending you zeros."
        device.stop_grabbing_local()

    device.error.side_effect = report_error

    device.wait()

    assert device.status_real == 0
    assert device.abort is True
    device.error.assert_called_once()
    np.testing.assert_array_equal(device.last_image, np.zeros((2, 3)))
    np.testing.assert_array_equal(list(device.data_deque), device.last_image)
    if poll_completes:
        camera.get_data.assert_called_once_with()
        avantes.sleep.assert_not_called()
    else:
        camera.get_data.assert_not_called()
        assert camera.poll_scan.call_count == avantes.sleep.call_count == 10_001


def test_failed_sdk_prepare_resets_running_state_without_replacing_frame(measuring_device):
    device = measuring_device
    failure = RuntimeError("configuration rejected")
    device.camera.prepare_measure.side_effect = failure
    previous_frame = np.array([[31, 32, 33]])
    device.last_image = previous_frame

    device.wait()

    assert device.last_image is previous_frame
    assert not device.data_deque
    assert device.status_real == 0
    assert not device.grabbing
    device.error.assert_called_once_with(failure)
    device.camera.measure.assert_not_called()


@pytest.mark.parametrize(
    ("sdk_reply", "status_code", "result", "state"),
    [
        (True, 20073, 0, "ON"),
        (True, 20072, 0, "RUNNING"),
        (True, 99999, 0, "UNKNOWN"),
        ("status query failed", 20073, "status query failed", "FAULT"),
    ],
)
def test_sdk_status_is_translated_to_tango_state(
    device, avantes, monkeypatch, sdk_reply, status_code, result, state
):
    monkeypatch.setattr(avantes.DevState, "UNKNOWN", 7, raising=False)
    device._GetStatus = Mock(return_value=sdk_reply)
    device.status_real = status_code

    assert device.get_controller_status_local() == result
    assert device.get_state() == getattr(avantes.DevState, state)
    device._GetStatus.assert_called_once_with()


def test_registering_camera_keeps_state_archive_binding(device):
    device.register_variables_for_archive()

    reader, dtype = device.archive_state["State"]
    assert reader() == device.get_state()
    assert dtype == "int8"
