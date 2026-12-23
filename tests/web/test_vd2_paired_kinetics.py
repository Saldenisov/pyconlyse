"""Regression checks for VD2 wavelength selection and pointwise precision."""
import math

import numpy as np
import pytest

from vd2_paired_kinetics import KineticAnalysis, SpectralBand


def test_lamp_matching_uses_reference_rows_separate_from_kinetics():
    wavelengths = np.array([580., 595., 600., 605., 620.])
    time = np.arange(3.)
    dark = np.ones((5, 3))
    band = SpectralBand(600, 5, 1)
    matching = KineticAnalysis(dark, wavelengths, time, band, "lamp_matched", 3)
    adjacent = KineticAnalysis(dark, wavelengths, time, band, "mean_pair_od", 3)
    for a, b in ((100, 200), (100, 200), (200, 100)):
        absorption, base = dark + a, dark + b
        matching.add(absorption, base)
        adjacent.add(absorption, base)
    matching.calculate()
    adjacent.calculate()
    np.testing.assert_allclose(matching.values, 0, atol=1e-10)
    assert adjacent.estimate_mod > 90
    np.testing.assert_array_equal(matching.time, time[1:])


def test_precision_checks_every_time_point_when_mean_od_cancels():
    wavelengths = np.array([590., 600., 610.])
    time = np.arange(3.)
    dark = np.full((3, 3), 10.)
    band = SpectralBand(600, 5, 1)
    result = KineticAnalysis(dark, wavelengths, time, band, "mean_pair_od", 3, [dark] * 4)
    for block in range(8):
        sign = (1 if block % 4 < 2 else -1)
        for _ in range(20):
            absorption = dark + 100
            base = dark + 100 * 10 ** (np.array([0, 10, -10]) * sign / 1000)
            result.add(absorption, base)
    result.calculate()
    assert result.estimate_mod == pytest.approx(0, abs=1e-10)
    assert result.error_mod == np.max(result.errors) and result.error_mod > 1
    with pytest.raises(ValueError, match="outside"):
        SpectralBand(650, 5, 1).columns(wavelengths)


@pytest.mark.parametrize("method", ["mean_pair_od", "od_of_means"])
@pytest.mark.parametrize("width", [1, 13])
def test_unmatched_estimates_preserve_batch_order_and_incomplete_tail(method, width):
    rng = np.random.default_rng(42)
    dark = rng.random((3, width + 1))
    dark_blocks = [dark + k for k in range(4)]
    result = KineticAnalysis(dark, [590, 600, 610], np.arange(width + 1),
                             SpectralBand(600, 5, 1), method, 3, dark_blocks)
    images = rng.uniform(10, 100, size=(2, 185, 3, width + 1))

    def estimate(a, b):
        if method == "od_of_means":
            a, b = a.mean(axis=0, keepdims=True), b.mean(axis=0, keepdims=True)
        return (1000 * np.log10(b / a).mean(axis=0),
                1000 / math.log(10) * (1 / a - 1 / b).mean(axis=0))

    for count, (absorption, base) in enumerate(zip(*images), 1):
        assert result.add(absorption, base) == (count % 20 == 0)
        if count not in (19, 20, 159, 160, 180, 185):
            continue
        result.calculate()
        a, b = images[:, :count, 1, 1:] - dark[1, 1:]
        values, gradient = estimate(a, b)
        np.testing.assert_array_equal(result.values, values)
        assert result.pairs_used == count
        if count < 160:
            assert result.errors is result.error_mod is None
            continue
        blocks = np.array([estimate(a[i:i + 20], b[i:i + 20])[0] for i in range(0, count - 19, 20)])
        merged = blocks[:8].reshape(4, 2, width).mean(axis=1)
        short = blocks.std(axis=0, ddof=1) / np.sqrt(len(blocks))
        long = merged.std(axis=0, ddof=1) / 2
        dark_error = np.array(dark_blocks)[:, 1, 1:].std(axis=0, ddof=1) / 2
        expected = np.hypot(np.maximum(short, long), gradient * dark_error)
        np.testing.assert_array_equal(result.errors, expected)
        assert result.error_mod == expected.max()
    if width > 1:
        assert not result._a and not result._b
        assert len(result._sums.blocks) == 9


@pytest.mark.parametrize("method", ["mean_pair_od", "od_of_means"])
def test_nonpositive_block_disables_error_but_only_invalidates_mean_of_pair_ods(method):
    dark = np.ones((3, 4))
    result = KineticAnalysis(dark, [590, 600, 610], np.arange(4),
                             SpectralBand(600, 5, 1), method, 3, [dark] * 4)
    for i in range(160):
        result.add(dark if i < 20 else dark + 8, dark + 7)
        if i == 19:
            result.calculate()
            assert result.values is None
    result.calculate()
    assert result.errors is result.error_mod is None
    if method == "mean_pair_od":
        assert result.values is None and result.pairs_used == 0
    else:
        np.testing.assert_array_equal(result.values, np.zeros(3))
        assert result.pairs_used == 160


@pytest.mark.parametrize("method", ["lamp_matched", "sam_matched", "sam_od_of_means"])
def test_matched_and_sam_store_only_required_features(method):
    dark = np.ones((3, 4))
    result = KineticAnalysis(dark, [590, 600, 610], np.arange(4),
                             SpectralBand(600, 5, 1), method, 3)
    result.add(dark + 1, dark + 2)
    for _, probe, trace in (result._a[0], result._b[0]):
        assert (probe is not None) == method.endswith("_matched")
        assert (trace is not None) == method.startswith("sam_")
    result.calculate()
    np.testing.assert_array_equal(result.values, np.full(3, 1000 * np.log10(2)))
