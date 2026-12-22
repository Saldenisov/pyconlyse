"""Synthetic Basler replays for the single-frame alignment path."""

import hashlib
from types import SimpleNamespace

import numpy as np
import pytest

from DeviceServers.control.laser_pointing import beam_metrics
from DeviceServers.control.laser_pointing.aperture_geometry import aperture_image_residual
from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing


def _beam_pair():
    y, x = np.indices((96, 128))
    beam = np.uint8(212 * np.exp(-0.5 * (((x - 60) / 11) ** 2 + ((y - 47) / 9) ** 2)))
    return beam, beam * ((x - 65) ** 2 + (y - 46) ** 2 < 15**2)


@pytest.mark.parametrize("layout", ["mono", "rgb", "stacked", "strided"])
def test_single_frame_matches_repeated_median_with_one_blur(monkeypatch, layout):
    def transfer(frame):
        if layout == "strided":
            return frame[:, ::-1].astype(float, order="F")
        if layout == "mono":
            return frame
        rgb = np.stack([frame, frame // 2, frame], axis=-1)
        if layout == "stacked":
            return rgb.transpose(2, 0, 1).reshape(-1, 128)
        return rgb

    opened, closed = map(transfer, _beam_pair())
    options = dict(width=128, height=96, threshold=10)
    expected = beam_metrics.beam_contour_symmetry(
        [opened] * 3, include_preview=True, **options
    )
    expected.pop("sample_count")
    residual = aperture_image_residual([opened] * 3, [closed] * 3, **options)
    blur = beam_metrics.cv2.GaussianBlur
    blurs = []

    def count_blur(*args, **kwargs):
        blurs.append(args[1])
        return blur(*args, **kwargs)

    monkeypatch.setattr(beam_metrics.cv2, "GaussianBlur", count_blur)
    actual = beam_metrics.beam_contour_symmetry(
        [opened], include_preview=True, **options
    )
    assert actual.pop("sample_count") == 1
    assert actual == expected
    assert blurs == [(3, 3)]
    assert aperture_image_residual([opened], [closed], **options) == residual


def test_replay_preserves_accepted_ids_and_hashes_each_transfer_once(monkeypatch):
    beam, _ = _beam_pair()
    shifted = np.roll(beam, 1, axis=1)
    stream = [beam, beam.copy(), np.zeros_like(beam), shifted]
    frames = iter(stream)
    c = object.__new__(DS_LaserPointing)
    c._active_point = "point3"
    c.ds_dict = {"Camera": "camera"}
    c.devices = {
        "camera": SimpleNamespace(
            width=128, height=96, center_gravity_threshold=10, isgrabbing=True
        )
    }
    c._raise_if_cancelled = lambda: None
    c._interruptible_sleep = lambda _: None
    c._fresh_camera_image = lambda _: next(frames)
    config = c._normalise_search_config(
        {
            "alignment_objective": "centering",
            "centering_strategy": "learned_response",
            "samples": 2,
            "invalid_frame_retries": 2,
        }
    )
    expected = [
        hashlib.blake2b(image.tobytes(), digest_size=16).hexdigest()
        for image in (beam, shifted)
    ]
    calls = []
    digest = hashlib.blake2b

    def counted(data, **options):
        calls.append(len(data))
        return digest(data, **options)

    monkeypatch.setattr(hashlib, "blake2b", counted)
    c._measure_point("point3", config)
    assert calls == [beam.nbytes] * len(stream)
    assert c._last_profile_frame_ids == expected
    assert [item.hex() for item in c._alignment_frame_hashes] == expected
    np.testing.assert_array_equal(
        c._last_profile_image, np.median(np.stack([beam, shifted]), axis=0)
    )
