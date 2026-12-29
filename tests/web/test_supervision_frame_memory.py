"""Numerical and lifetime checks on local SuperVision camera observations."""

import numpy as np
import pytest
from web.backend import supervision_diagnostics as diag


def _reference(image, threshold):
    weights = np.maximum(image.astype(np.float64) - threshold, 0)
    return (
        np.count_nonzero(weights),
        weights.sum(),
        weights.sum(axis=0),
        weights.sum(axis=1),
    )


@pytest.mark.parametrize("threshold", [0.0, 3.5, 24.8608, 254.5, 255.0])
@pytest.mark.parametrize(
    "shape", [(2, 2), (509, 641), (576, 768), (3, 65537), (65537, 3)]
)
def test_spot_profiles_preserve_full_frame_reductions(threshold, shape):
    image = np.random.default_rng(42).integers(256, size=shape, dtype=np.uint8)
    image[0, :] = 255
    image[:, 0] = 255
    image[1, 1] = 0
    expected = _reference(image, threshold)
    image.setflags(write=False)
    actual = diag._spot_profiles(image, threshold, float(image.max()))
    assert actual[:2] == expected[:2]
    for profile, full in zip(actual[2:], expected[2:]):
        assert profile.dtype == full.dtype
        assert profile.tobytes() == full.tobytes()


@pytest.mark.parametrize("level", [0, 9, 255])
def test_uniform_field_does_not_allocate_weights(monkeypatch, level):
    image = np.full((288, 384), level, dtype=np.uint8)
    monkeypatch.setattr(
        diag.np, "subtract", lambda *a, **k: pytest.fail("unexpected weight array")
    )
    result = diag.analyse_u8(image.tobytes(), 384, 288)
    assert not result["valid"]
    assert result["total_intensity"] == result["foreground_fraction"] == 0
    assert result["x"] is result["y"] is None
    assert result["profiles"] == {"x": [0.0] * 384, "y": [0.0] * 288}


def test_quiet_beam_strips_preserve_centroid_and_skip_empty_rows(monkeypatch):
    image = np.full((576, 768), 10, dtype=np.uint8)
    image[0] = image[:, 0] = 11
    image[-1] = 10
    image[221:340, 90:113] = 255
    image[-2, 300:303] = 171
    sizes = []
    subtract = diag.np.subtract

    def bounded(block, *args, **kwargs):
        sizes.append(block.size)
        return subtract(block, *args, **kwargs)

    monkeypatch.setattr(diag.np, "subtract", bounded)
    result = diag.analyse_u8(image.tobytes(), 768, 576)
    assert result["threshold"] == 13.5
    assert sizes and max(sizes) <= 32768 and sum(sizes) < image.size
    count, total, px, py = _reference(image, result["threshold"])
    assert result["foreground_fraction"] == count / image.size
    assert result["total_intensity"] == total
    assert result["profiles"] == {"x": px.tolist(), "y": py.tolist()}
    assert result["x"] == np.dot(px, np.arange(768)) / total
    assert result["y"] == np.dot(py, np.arange(576)) / total
