from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from DeviceServers.cameras.andor.DS_ANDOR_CCD import DS_ANDOR_CCD


@pytest.fixture
def newton():
    device = object.__new__(DS_ANDOR_CCD)
    lock = RLock()
    device._get_lifecycle_lock = lambda: lock
    device.camera = Mock(
        get_temperature_range=Mock(return_value=(-90, 20)),
        acquisition_in_progress=Mock(return_value=False),
        get_read_mode=Mock(return_value="multi_track"),
        get_multi_track_mode_parameters=Mock(return_value=(2, 4, 3)),
        get_detector_size=Mock(return_value=(1024, 256)),
    )
    device._v0_orders = Mock(has_active=Mock(return_value=False))
    device._live_triplets = Mock()
    device._update_temperature_status = Mock()
    return device


def test_temperature_does_not_enable_cooling_and_rejects_bad_target(newton):
    newton.write_temperature_target(-45)
    newton.camera.set_temperature.assert_called_once_with(-45, enable_cooler=False)
    newton.camera.set_cooler.assert_not_called()
    with pytest.raises(ValueError, match="whole number"):
        newton.write_temperature_target(-45.5)
    newton.write_cooler_on(False)
    newton.camera.set_cooler.assert_called_once_with(False)
    newton._v0_orders.has_active.return_value = True
    with pytest.raises(RuntimeError, match="Stop V0 acquisition"):
        newton.write_cooler_on(True)


def test_track_count_keeps_track_height_and_offset_and_requires_idle_detector(newton):
    newton._apply_read_mode = Mock()
    newton.camera.acquisition_in_progress.return_value = True
    with pytest.raises(RuntimeError, match="Stop Newton"):
        newton.write_track_count(3)
    newton._apply_read_mode.assert_not_called()
    newton.camera.acquisition_in_progress.return_value = False
    newton.write_track_count(3)
    newton._apply_read_mode.assert_called_once_with(1, {"MultiTrack": (3, 4, 3)})
    newton._live_triplets.reset.assert_called_once()


def test_i2c_geometry_change_requires_a_new_axis_for_v0(newton):
    newton.current_width = 3
    newton._i2c_wavelengths = np.array([])
    newton.linked_spectrograph_ds = ""
    newton.wavelengths_file = ""
    with pytest.raises(RuntimeError, match="requires a finite explicit calibration"):
        newton._v0_refresh_calibration(3)
    newton._i2c_wavelengths = np.array([400., 500., 600.])
    newton._v0_refresh_calibration(3)
    np.testing.assert_equal(newton._v0_wavelengths, [400., 500., 600.])
