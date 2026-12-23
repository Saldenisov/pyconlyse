"""Axis selection uses all finite kinetics samples, including hidden traces."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_cleaning_math import can_use_log_scale
from treatment_service import TreatmentDataService


@pytest.mark.parametrize(
    "values, expected",
    [
        ([], False),
        ([np.inf], False),
        ([np.nan, -np.inf, np.inf], False),
        ([np.nan, -np.inf, np.inf, np.nextafter(0.0, 1.0)], True),
        ([np.inf, np.finfo(float).max], True),
        ([1.0, -0.0], False),
        ([np.nan, -np.inf, 2.0, 0.0], False),
        ([np.inf, -np.inf, -1.0, 2.0], False),
    ],
)
def test_log_scale_ignores_only_nonfinite_samples(values, expected):
    traces = np.array([values], dtype=float)
    assert can_use_log_scale(traces) is expected


def test_preview_uses_unsampled_trace_to_choose_axis(monkeypatch):
    measurements = [
        SimpleNamespace(data=np.full((2, 3), value)) for value in (3.0, -1.0, 3.0)
    ]
    opener = SimpleNamespace(give_all_maps=lambda path: measurements)
    info = SimpleNamespace(timedelays=[1.0, 2.0, 3.0])
    service = TreatmentDataService()
    monkeypatch.setattr(service, "_get_opener_and_info", lambda path: (opener, info))
    view = service.get_cleaning_view("sample", {"paths": {"ABS": "sample.his"}}, trace_limit=2)
    assert [row["index"] for row in view["traces"]] == [0, 2]
    assert view["y_axis_type"] == "linear"
