"""SDK calls made by the Newton Tango adapter using an offline camera."""

from threading import RLock
from unittest.mock import Mock, call

import pytest

from DeviceServers.cameras.andor.DS_ANDOR_CCD import DS_ANDOR_CCD


@pytest.fixture
def device():
    newton = object.__new__(DS_ANDOR_CCD)
    lock = RLock()
    newton._get_lifecycle_lock = lambda: lock
    newton._require_verified_power = Mock()
    newton._v0_orders = Mock()
    newton.camera = Mock()
    newton._update_image_geometry_from_mode = Mock()
    newton._update_amp_mode_state = Mock()
    return newton


@pytest.mark.parametrize(("code", "controls", "expected"), [
    (0, {}, call.set_read_mode("fvb")),
    ("1", {"MultiTrack": [2, 4, 3]}, call.setup_multi_track_mode(number=2, height=4, offset=3)),
    (1, {"MultiTrack": [0, -1, -3]}, call.setup_multi_track_mode(number=1, height=1, offset=0)),
    (2, {}, call.set_read_mode("random_track")),
    (3, {"SingleTrack": [-1, 0]}, call.setup_single_track_mode(center=0, width=1)),
    (4, {}, call.setup_image_mode(hstart=3, hend=103, vstart=1, vend=21, hbin=2, vbin=4)),
    (99, {}, call.setup_multi_track_mode(number=2, height=1, offset=0)),
])
def test_read_mode_then_geometry(device, code, controls, expected):
    device.offsetX_value, device.offsetY_value = 3, 1
    device.current_width, device.current_height = 100, 20
    device.binning_horizontal_value, device.binning_vertical_value = 2, 4
    device._apply_read_mode(code, controls)
    assert device.camera.mock_calls == [expected]
    device._update_image_geometry_from_mode.assert_called_once_with(device.camera)


@pytest.mark.parametrize(("mode", "expected"), [
    ("kinetic", call.setup_kinetic_mode(num_cycle=3, cycle_time=0.01, num_acc=2, cycle_time_acc=0.002)),
    ("accum", call.setup_accum_mode(num_acc=2, cycle_time_acc=0.002)),
    ("fast_kinetic", call.setup_fast_kinetic_mode(num_acc=3, cycle_time_acc=0.002)),
    ("cont", call.setup_cont_mode(cycle_time=0.01)),
    ("single", call.set_acquisition_mode("single")),
])
def test_acquisition_preserves_sdk_units_and_order_invalidation(device, mode, expected):
    device.current_acquisition_mode = mode
    device.n_kinetics, device.n_average = 3, 2
    device.kinetic_time_local, device.accumulate_time_local = 0.01, 0.002
    device._apply_acquisition_mode_settings()
    device._require_verified_power.assert_called_once()
    device._v0_orders.invalidate.assert_called_once_with("CONFIG_CHANGED", "_apply_acquisition_mode_settings")
    assert device.camera.mock_calls == [expected]


@pytest.mark.parametrize(("speed", "output", "index"), [(2, 1, 2), ([3, 2], 3, 2), ((3,), 3, 4), ([], 1, 4)])
def test_amplifier_defaults_and_speed_variants(device, speed, output, index):
    device.ad_channel_value, device.oamp_value = 0, 1
    device.hsspeed_value, device.gain_value = 4, 5
    device._apply_amp_mode_from_controls({"HSSpeed": speed, "PreAmpGain": "6"})
    assert device.camera.mock_calls == [call.set_amp_mode(channel=0, oamp=output, hsspeed=index, preamp=6)]
    device._update_amp_mode_state.assert_called_once_with(device.camera)


def test_power_guard_rejects_settings_before_invalidating_order_or_writing_sdk(device):
    device._require_verified_power.side_effect = RuntimeError("Newton power is not confirmed")
    with pytest.raises(RuntimeError, match="power is not confirmed"):
        device._apply_acquisition_mode_settings()
    device._v0_orders.invalidate.assert_not_called()
    assert device.camera.mock_calls == []
