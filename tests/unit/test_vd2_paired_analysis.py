"""Numerical contracts for the map shared by VD2 acquisition and H5 recovery."""

import math

import numpy as np
import pytest

from web.backend.vd2_paired_analysis import BLOCK_PAIRS, MIN_BLOCKS, DetectorROI, PairedAnalysis


@pytest.mark.parametrize("layout", ["C", "F", "reversed"])
@pytest.mark.parametrize("dtype", [np.uint16, np.float32])
def test_pair_maps_match_full_plane_arithmetic_across_strips(layout, dtype):
    rng = np.random.default_rng(42)
    shape = 111, 517
    dark = rng.uniform(0, 100, shape)
    samples = rng.integers(0, 500, (2, *shape)).astype(dtype)
    if dtype == np.float32:
        samples[0, 31:34, 400] = [np.nan, np.inf, -np.inf]
    if layout == "F":
        dark = np.asfortranarray(dark)
        samples = [np.asfortranarray(x) for x in samples]
    elif layout == "reversed":
        samples = samples[:, ::-1, ::-1]
    a, b = samples
    for array in (a, b, dark):
        array.setflags(write=False)
    absorption = a.astype(float) - dark
    base = b.astype(float) - dark
    valid = (absorption > 0) & (base > 0) & np.isfinite(absorption) & np.isfinite(base)
    expected = np.full_like(dark, np.nan)
    expected[valid] = np.log10(base[valid]) - np.log10(absorption[valid])
    analysis = PairedAnalysis(dark, None)
    assert not analysis.add(a, b)
    np.testing.assert_array_equal(analysis.valid_count, valid)
    np.testing.assert_array_equal(analysis.map(), expected)


def test_precision_blocks_use_unlogged_counts_and_restart_after_invalid_pixel():
    shape = 63, 317
    rng = np.random.default_rng(987)
    dark = rng.uniform(0, 10, shape)
    roi = DetectorROI(2, 60, 10, 308, *shape)
    section = roi.slices
    blocks = [dark[section] + i for i in range(4)]
    analysis = PairedAnalysis(dark, roi, blocks)
    gradient = np.zeros_like(dark[section])
    values = []
    running_sum = 0.0
    for i in range(BLOCK_PAIRS * MIN_BLOCKS):
        a, b = rng.integers(100, 1000, (2, *shape), dtype=np.uint16)
        x, y = a.astype(float) - dark, b.astype(float) - dark
        values.append(float(1000 * (np.log10(y) - np.log10(x))[section].mean()))
        running_sum += values[-1]
        gradient += 1000 / math.log(10) / gradient.size * (1.0 / x[section] - 1.0 / y[section])
        done = analysis.add(a, b)
        assert done == ((i + 1) % BLOCK_PAIRS == 0)
    np.testing.assert_array_equal(analysis._gradient, gradient)
    assert analysis.estimate_mod == running_sum / len(values)
    assert analysis.block_mean == [np.mean(values[i:i + BLOCK_PAIRS]) for i in range(0, len(values), BLOCK_PAIRS)]
    assert analysis.error_mod is not None
    a[58, 300] = 0
    assert not analysis.add(a, b)
    assert analysis.error_mod is None and analysis.estimate_mod is None
    assert not analysis.block_mean and analysis.roi_pair_count == 0 and not analysis._gradient.any()
    assert analysis.valid_count[58, 300] == len(values)


def test_mismatched_detector_shape_does_not_partially_update_a_pair():
    analysis = PairedAnalysis(np.zeros((4, 3)), None)
    with pytest.raises(ValueError, match="dimensions"):
        analysis.add(np.ones((4, 3)), np.ones((5, 3)))
    assert not analysis.valid_count.any() and not analysis.od_sum.any()
