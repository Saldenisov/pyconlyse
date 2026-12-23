"""Exact float64 sums on integer detector maps and fallback for wide counts."""

from pathlib import Path
import sys

import numpy as np
import pytest


BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_cleaning_math import _exact_integer_sums, kinetics_traces, map_surface


@pytest.mark.parametrize("dtype", ["uint8", "uint16", ">u2", "int16", "uint32", "int32"])
def test_integer_detector_views_match_both_original_reductions(dtype):
    bounds = np.iinfo(dtype)
    data = np.random.default_rng(591).integers(bounds.min, bounds.max, size=(17, 513)).astype(dtype)
    data[:, :2] = [bounds.min, bounds.max]
    data.flags.writeable = False
    maps = [data.T, data.T[::-1, ::-1], data.T.copy()]
    traces = kinetics_traces(maps, context="SAM cleaning")
    expected = np.asarray(maps, dtype=float).mean(axis=1)
    assert traces.tobytes() == expected.tobytes()
    for detector, trace in zip(maps, traces):
        assert map_surface(detector, trace) == np.asarray(detector, dtype=float).mean(axis=0).sum()


def test_accumulator_bound_includes_most_negative_signed_count():
    # Broadcasting exercises the exact boundary without allocating a large map.
    pixel = np.array(-2**31, dtype=np.int32)
    assert _exact_integer_sums(np.broadcast_to(pixel, (2**22, 1)))
    assert not _exact_integer_sums(np.broadcast_to(pixel, (2**22 + 1, 1)))


def test_wide_integer_cancellation_preserves_source_order_for_surface():
    data = np.ones((8, 4), dtype=np.int64, order="F")
    data[0, 0], data[-1, 0] = 10**16, -(10**16)
    trace = kinetics_traces([data], context="SAM cleaning")[0]
    expected = np.asarray([data], dtype=float).mean(axis=1)[0]
    assert trace.tobytes() == expected.tobytes()
    surface = np.asarray(data, dtype=float).mean(axis=0).sum()
    assert trace.sum() != surface
    assert map_surface(data, trace) == surface
