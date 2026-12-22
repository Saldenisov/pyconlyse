"""LImA frame and ownership invariants. No native drivers, devices or database."""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest


@pytest.fixture
def camera():
    from DeviceServers.cameras.hamamatsu_streak.lima_readout import LimaReadout

    detector = object.__new__(LimaReadout)
    detector.simulated = False
    detector._running = True
    detector._next = 0
    detector.acquisition_in_progress = Mock(return_value=True)
    detector.camera = Mock()
    detector.camera.getLostFrames.return_value = 0
    detector.control = Mock()
    detector.control.buffer.return_value.getNumber.return_value = 4
    detector.control.getStatus.return_value.ImageCounters.LastImageReady = 0
    detector.control.ReadImage.return_value = SimpleNamespace(
        buffer=np.full((2, 4), 20, np.uint16), frameNumber=0, timestamp=0.125
    )
    return detector


def test_frame_owns_pixels_and_preview_does_not_consume_queue(camera):
    preview, metadata = camera.read_newest_image(peek=True, return_info=True)
    frame, queued = camera.read_oldest_image(peek=False, return_info=True)
    camera.control.ReadImage.return_value.buffer[:] = 99
    assert metadata == queued and queued.timestamp_us == 125000
    assert np.all(preview == 20) and np.all(frame == 20)
    assert camera.read_oldest_image(peek=False, return_info=True) is None


def test_lost_or_overwritten_frames_are_not_relabelled(camera):
    camera.camera.getLostFrames.return_value = 1
    with pytest.raises(RuntimeError, match="lost frames"):
        camera.read_oldest_image(peek=False, return_info=True)
    camera.camera.getLostFrames.return_value = 0
    camera.control.getStatus.return_value.ImageCounters.LastImageReady = 4
    with pytest.raises(RuntimeError, match="ring overrun"):
        camera.read_oldest_image(peek=False, return_info=True)
    camera.control.ReadImage.assert_not_called()
    assert camera._next == 0


@pytest.mark.parametrize("index,stamp", [(1, 0), (0, -1), (0, float("nan"))])
def test_invalid_metadata_never_advances_sequence(camera, index, stamp):
    camera.control.ReadImage.return_value.frameNumber = index
    camera.control.ReadImage.return_value.timestamp = stamp
    with pytest.raises(RuntimeError, match="buffer index or timestamp"):
        camera.read_oldest_image(peek=False, return_info=True)
    assert camera._next == 0


def test_trigger_readback_mismatch_blocks_start(camera):
    camera._running = False
    camera._mode = "ext"
    camera._exposure = 0.01
    camera._roi = (0, 2048, 0, 2048, 1, 1)
    camera._read_roi = lambda: camera._roi
    camera.get_trigger_mode = lambda: "int"
    with pytest.raises(RuntimeError, match="trigger changed"):
        camera.start_acquisition(mode="sequence", nframes=8)
    camera.control.startAcq.assert_not_called()
    assert not camera._running


def test_failure_after_arm_attempt_still_stops(camera):
    camera.simulated = True
    camera._running = False
    camera._exposure = 0.01
    camera._roi = (0, 512, 0, 512, 1, 1)
    camera._read_roi = lambda: camera._roi
    camera.control.startAcq.side_effect = TimeoutError("uncertain start")
    with pytest.raises(TimeoutError):
        camera.start_acquisition(mode="sequence", nframes=8)
    camera.acquisition_in_progress.return_value = False
    camera.core = SimpleNamespace(AcqStatus=SimpleNamespace(AcqReady=1))
    camera.interface = Mock()
    camera.interface.getStatus.return_value.acq = 1
    camera.stop_acquisition()
    camera.control.stopAcq.assert_called_once_with()
    assert not camera._running
