"""Direct comparisons to the historical masked logarithms on VD2 maps."""

import numpy as np
import pytest
from utilities.dataio.vd2_spectral_od import (
    SPECTRAL_INDIVIDUAL,
    SPECTRAL_SUM,
    calculate,
    log10_ratio,
)


def _reference(numerator, denominator):
    a, b = np.asarray(numerator, dtype=float), np.asarray(denominator, dtype=float)
    valid = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0)
    result = np.full(a.shape, np.nan)
    result[valid] = np.log10(a[valid]) - np.log10(b[valid])
    return result


@pytest.mark.parametrize("shape", [(), (5,), (3, 0), (1, 200), (640, 508), (257, 131)])
@pytest.mark.parametrize("invalid", [False, True])
def test_log_ratio_matches_masked_reference_exactly(shape, invalid):
    rng = np.random.default_rng(345)
    a, b = (np.asarray(rng.lognormal(size=shape)) for _ in range(2))
    if invalid and a.size:
        a.flat[::19] = np.nan
        a.flat[1::19] = -1
        b.flat[2::19] = 0
        b.flat[3::19] = np.inf
    for x, y in ((a, b), (a.T, b.T), (a.astype("f4"), b.astype("f4"))):
        x.flags.writeable = False
        y.flags.writeable = False
        with np.errstate(all="raise"):
            actual = log10_ratio(x, y)
            expected = _reference(x, y)
        assert actual.shape == expected.shape
        assert actual.tobytes() == expected.tobytes()


def test_log_ratio_does_not_form_an_overflowing_quotient():
    a, b = np.array([1e300, 1e-300]), np.array([1e-300, 1e300])
    with np.errstate(all="raise"):
        np.testing.assert_array_equal(log10_ratio(a, b), [600, -600])
    with pytest.raises(ValueError, match="shapes"):
        log10_ratio(a, b[:, None])


@pytest.mark.parametrize("mode", [SPECTRAL_SUM, SPECTRAL_INDIVIDUAL])
def test_spectral_reductions_ignore_invalid_pixels_and_reject_no_matches(mode):
    noise = np.ones((3, 5))
    a = np.array([noise * 3, noise * 3])
    b = np.array([noise * 3, noise * 3])
    a[:, :, 3:] = 5
    b[:, :, 3:] = 9
    a[0, 0, 3] = np.nan
    a[:, 1, 4] = np.nan
    ids = np.arange(2)
    result = calculate(
        (ids, a.__getitem__), (ids, b.__getitem__), noise, mode, log10_ratio, (0, 3)
    )
    expected = np.zeros_like(noise)
    expected[:, 3:] = np.log10(2)
    expected[1, 4] = np.nan
    np.testing.assert_allclose(result, expected, atol=1e-15)
    a.fill(np.nan)
    with pytest.raises(ValueError, match="No usable ABS/BASE matches"):
        calculate(
            (ids, a.__getitem__), (ids, b.__getitem__), noise, mode, log10_ratio, (0, 3)
        )
