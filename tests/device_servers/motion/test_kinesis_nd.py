from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from DeviceServers.motion.kinesis.nd_filter import Filter, COUNTS_MM


def drive():
    motor = Mock()
    motor.get_device_info.return_value = SimpleNamespace(
        model_no="KST101", serial_no=0xFFFFFFFF, mod_state=32, hw_ver=3, nchannels=1)
    motor.get_status.return_value = ["enabled"]
    motor.get_position.return_value = 1270088
    filt = Filter(factory=lambda: motor)
    return filt, motor


def test_controller_scale_and_no_implicit_motion():
    f, m = drive()
    assert f.connect()["position_mm"] == pytest.approx(.17)
    assert round(COUNTS_MM * .16) == 1195377
    m.move_to.assert_not_called()
    m.home.assert_not_called()
    f.move(1270088, .16)
    m.move_to.assert_called_once_with(1195377, scale=False)
    assert f.read()["moving"]
    m.get_position.return_value = 1195377
    assert f.read()["ready"]
    with pytest.raises(RuntimeError, match="changed"):
        f.move(1270088, .16)
    m.move_to.assert_called_once()


@pytest.mark.parametrize("target", [-.01, 6.01, float("nan"), float("inf")])
def test_bad_target(target):
    f, m = drive()
    f.connect()
    with pytest.raises(ValueError):
        f.move(1270088, target)
    m.move_to.assert_not_called()


def test_identity_and_status():
    f, m = drive()
    m.get_device_info.return_value.mod_state = 33
    with pytest.raises(RuntimeError):
        f.connect()
    m.close.assert_called_once()
    m.get_device_info.return_value.mod_state = 32
    f.connect()
    m.get_status.return_value = ["enabled", "moving_fw"]
    with pytest.raises(RuntimeError):
        f.move(1270088, .1)
    with pytest.raises(RuntimeError):
        f.connect()
    f.stop()
    m.stop.assert_called_once_with(sync=False)
    m.move_to.assert_not_called()


def test_fault_timeout_and_no_replay():
    f, m = drive()
    f.connect()
    f.move(1270088, .16)
    f.clock = lambda: f.deadline + 1
    assert "not confirmed" in f.read()["error"]
    assert not f.read()["ready"]
    m.get_position.side_effect = TimeoutError()
    with pytest.raises(RuntimeError):
        f.read()
    assert f.read()["position_mm"] is None
    m.move_to.assert_called_once()

