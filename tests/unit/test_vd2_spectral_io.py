"""Numerics and detector I/O for matched VD2 spectra."""

from collections import Counter

import numpy as np
import pytest
from utilities.dataio import vd2_spectral_match as match
from utilities.dataio import vd2_spectral_od as od


@pytest.mark.parametrize("stride", [None, 2])
@pytest.mark.parametrize("mode", od.SPECTRAL_MODES)
def test_small_inputs_do_not_read_selected_bases_twice(stride, mode):
    raw = np.full((8, 8, 10), 80, dtype=np.uint16)
    raw[::2, :, 3:] = 40
    noise = np.zeros((8, 10))
    ids = np.arange(8)
    calls = Counter()

    def read(index):
        calls[index] += 1
        return raw[index]

    result = od.calculate(
        (ids[::2], read),
        (ids[1::2], read),
        noise,
        mode,
        od.log10_ratio,
        (0, 3),
        frame_stride=stride,
        column_window=(1, 7),
    )
    np.testing.assert_array_equal(result[:, :3], 0)
    np.testing.assert_allclose(result[:, 3:], np.log10(2))
    assert calls == Counter(ids)


def test_unused_bases_do_not_require_smoothed_spectra(monkeypatch):
    filters = []
    original = od.gaussian_filter1d

    def track(values, *args, **kwargs):
        filters.append(values.size)
        return original(values, *args, **kwargs)

    monkeypatch.setattr(od, "gaussian_filter1d", track)
    monkeypatch.setattr(match, "gaussian_filter1d", track)
    noise = np.zeros((15, 5))
    ids = np.arange(256)
    result = od.calculate(
        ([0], lambda i: noise + 8),
        (ids, lambda i: noise + i + 1),
        noise,
        od.SPECTRAL_SUM,
        od.log10_ratio,
        (0, 2),
    )
    np.testing.assert_array_equal(result, 0)
    assert len(filters) == 2
