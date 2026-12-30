"""Numerics and detector I/O for matched VD2 spectra."""

from collections import Counter

import h5py
import numpy as np
import pytest
from utilities.dataio import vd2_photodiode as pd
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


def make_scope(handle, count, samples=10002):
    group = handle.create_group("oscilloscope")
    t = np.arange(count, dtype=float) / 10
    handle["camera_sequence"] = np.arange(count)
    handle["camera_timestamp_ms"] = t * 1000
    handle["raw_data"] = np.ones((count, 2, 4), dtype=np.uint16)
    group["timestamp_s"] = t + 3
    group["pc_request_time_s"] = t - 0.01
    group["pc_response_time_s"] = t + 0.01
    for name in ("C1", "C2"):
        ch = group.create_group(name)
        adc = np.zeros((count, samples), dtype="i1")
        if name == "C1":
            adc[:, 740:] = 50
        else:
            adc[:] = (np.arange(count) % 40 + 10)[:, None]
            ch["baseline_v"] = np.linspace(0.1, 0.3, count)
        ch["adc"] = adc
        for key, value in zip(pd.TRACE_FIELDS, (-1.48e-6, 2e-9, 0.04, 0, 119)):
            ch[key] = np.full(count, value, dtype=float)
    return group


def test_scope_batches_are_bounded_and_keep_per_trace_calibration(
    tmp_path, monkeypatch
):
    sizes = []
    original = h5py.Dataset.__getitem__

    def observe(dataset, *args, **kwargs):
        out = original(dataset, *args, **kwargs)
        if dataset.name.endswith("/adc"):
            sizes.append(out.nbytes)
        return out

    with h5py.File(tmp_path / "scope.h5", "w") as handle:
        g = make_scope(handle, 42)
        g["C2/gain_v"][17] = 0.03
        values = []
        for i in range(42):
            traces = [
                (g[ch]["adc"][i], *(g[ch][key][i] for key in pd.TRACE_FIELDS))
                for ch in ("C1", "C2")
            ]
            values.append(pd.pulse(*traces, g["C2/baseline_v"][i]))
        monkeypatch.setattr(h5py.Dataset, "__getitem__", observe)
        np.testing.assert_array_equal(pd.pulse_features(handle), values)
        assert len(sizes) == 8
        assert max(sizes) * 2 <= pd._TRACE_BLOCK_BYTES
        assert sum(sizes) == 2 * 42 * 10002

        sizes.clear()
        g["timestamp_s"][-1] = g["timestamp_s"][0]
        with pytest.raises(ValueError, match="synchronized"):
            pd.pulse_features(handle)
        assert not sizes


def test_scope_detects_bad_last_flash_in_short_block(tmp_path):
    with h5py.File(tmp_path / "scope.h5", "w") as handle:
        group = make_scope(handle, 14)
        group["C2/adc"][-1, -1] = 120
        with pytest.raises(ValueError, match="Clipped C2"):
            pd.pulse_features(handle)


@pytest.mark.parametrize("reverse", [False, True])
def test_paired_scan_has_bounded_lookahead_and_keeps_unmatched_means(reverse):
    from utilities.dataio.vd2_default_od import combined_od

    rng = np.random.default_rng(411)
    raw = rng.integers(10, 300, size=(198, 17, 38), dtype=np.uint16)
    raw[13:17] = 0
    raw[38:44] = raw[37]  # Ties across a window boundary.
    dark = np.full((17, 38), 3.0)
    ids = np.arange(len(raw))
    abs_ids = ids[(ids % 2 == int(reverse)) & (ids < 138) & (ids % 7 != 3)]
    base_ids = ids[(ids % 2 != int(reverse)) & (ids % 5 != 2)]
    expected = od.calculate(
        (abs_ids, raw.__getitem__),
        (base_ids, raw.__getitem__),
        dark,
        od.SPECTRAL_SUM,
        od.log10_ratio,
        (1, 21),
        2,
    )
    average = od.log10_ratio(
        raw[base_ids].mean(axis=0) - dark, raw[abs_ids].mean(axis=0) - dark
    )
    observed = set()

    def read_base(index):
        observed.add(index)
        return raw[index]

    def read_abs(index):
        assert observed == set(base_ids[base_ids <= index + od.MATCH_WINDOW * 2])
        return raw[index]

    result, matched = combined_od(
        (abs_ids, read_abs),
        (base_ids, read_base),
        dark,
        {"start": 1, "stop": 21},
        paired=True,
    )
    assert observed == set(base_ids)
    assert result.tobytes() == average.tobytes()
    assert matched.tobytes() == expected.tobytes()


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_matched_strips_share_valid_pixels_and_include_the_final_row(dtype):
    rng = np.random.default_rng(42)
    noise = rng.normal(size=(151, 509)).astype(dtype)
    a, b = [rng.normal(size=noise.shape).astype(dtype) for _ in range(2)]
    a[:65] = np.nan
    a[128, 12] = np.inf
    b[99, 14] = -np.inf
    scale = np.linspace(0.5, 1.5, len(noise), dtype=np.float64)
    scale[105] = np.nan
    totals = [np.ones(noise.shape, dtype=np.float64) for _ in range(2)]
    expected = [data.copy() for data in totals]
    x, y = a - noise, (b - noise) * scale[:, None]
    valid = np.isfinite(x) & np.isfinite(y)
    for result, signal in zip(expected, (x, y)):
        result[valid] += signal[valid]
    assert od._add_matched_pair(*totals, a, b, noise, scale)
    for actual, wanted in zip(totals, expected):
        np.testing.assert_array_equal(actual, wanted)
    a.fill(np.nan)
    assert not od._add_matched_pair(*totals, a, b, noise, scale)
