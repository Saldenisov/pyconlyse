"""Regression cases for the cleaning preview and SAM on detector maps."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_service import TreatmentDataService


STATE = {"paths": {"ABS": "synthetic.his"}}


def _service(monkeypatch, maps):
    wavelengths = np.arange(600, 600 - maps[0].shape[0], -1, dtype=float)
    delays = np.array([4.5, 0.2, 0.0, -1.5])
    info = SimpleNamespace(wavelengths=wavelengths, timedelays=delays)
    measurements = [
        SimpleNamespace(data=data, wavelengths=wavelengths, timedelays=delays) for data in maps
    ]
    opener = SimpleNamespace(give_all_maps=lambda path: measurements)
    service = TreatmentDataService()
    monkeypatch.setattr(service, "_get_opener_and_info", lambda path: (opener, info))
    return service


def test_preview_preserves_stacked_reduction_on_reversed_nonuniform_axes(monkeypatch):
    rng = np.random.default_rng(591)
    maps = [
        rng.normal(size=(129, 4)),
        rng.integers(10, 500, size=(4, 129), dtype=np.uint16).T,
        rng.normal(size=(129, 4))[::-1, ::-1],
        rng.normal(size=(129, 4)).astype(np.float32),
    ]
    expected = np.mean(np.asarray(maps, dtype=float), axis=1)
    view = _service(monkeypatch, maps).get_cleaning_view("sample", STATE)
    assert view["x"] == [4.5, 0.2, 0.0, -1.5]
    assert view["traces"] == [
        {"index": i, "y": trace.tolist()} for i, trace in enumerate(expected)
    ]
    assert view["average"] == expected.mean(axis=0).tolist()


def test_surface_rejection_uses_original_transposed_reduction_order(monkeypatch):
    # Cancellation makes the C-order trace differ from the source-order mean.
    data = np.ones((8, 4), order="F")
    data[0, 0], data[-1, 0] = 1e16, -1e16
    reference = np.mean(np.asarray([data], dtype=float), axis=1)[0].sum()
    diff = abs((reference - data.mean(axis=0).sum()) / reference * 100)
    assert diff > 0
    service = _service(monkeypatch, [data])
    summary = service.analyze_sam_cleaning("sample", STATE, 180.0, diff)
    assert summary["average_surface"] == reference
    assert summary["removed_by_surface"] == 1
    assert summary["removed_records"][0]["surface_diff_percent"] == diff


def test_sam_zero_trace_retains_source_index_and_angle_priority(monkeypatch):
    maps = [np.ones((8, 4)), np.zeros((8, 4)), np.ones((8, 4))]
    service = _service(monkeypatch, maps)
    summary = service.analyze_sam_cleaning("sample", STATE, 180.0, 100.0)
    assert summary["kept_indices"] == [0, 2]
    assert summary["removed_records"] == [{
        "index": 1, "pass_index": 1, "reason": "angle",
        "sam_angle": float("inf"), "surface_diff_percent": None,
    }]


def test_invalid_pixel_propagates_through_preview_and_sam(monkeypatch):
    maps = [np.ones((8, 4)), np.ones((8, 4))]
    maps[0][3, 1] = np.nan
    service = _service(monkeypatch, maps)
    view = service.get_cleaning_view("sample", STATE)
    np.testing.assert_array_equal(view["average"], [1, np.nan, 1, 1])
    summary = service.analyze_sam_cleaning("sample", STATE, 1.0, 1.0)
    assert np.isnan(summary["average_surface"])
    assert np.isnan(summary["sam_angles_sample"]).all()
    assert summary["kept_indices"] == [0, 1]


def test_mismatched_map_shapes_cannot_broadcast(monkeypatch):
    service = _service(monkeypatch, [np.ones((8, 4)), np.ones((1, 4))])
    with pytest.raises(ValueError):
        service.get_cleaning_view("sample", STATE)
    with pytest.raises(ValueError):
        service.analyze_sam_cleaning("sample", STATE, 1.0, 1.0)


def test_transposed_h5_preserves_web_selection_in_batch_output(tmp_path):
    h5py = pytest.importorskip("h5py")
    path = tmp_path / "synthetic.h5"
    maps = np.full((5, 9, 4), 100, dtype=np.uint16)
    maps[1] = 300
    maps[3] = 0
    delays = [4.5, 0.2, 0.0, -1.5]
    with h5py.File(path, "w") as source:
        source["raw_data"] = maps.transpose(0, 2, 1)
        source["wavelengths"] = np.arange(600, 591, -1)
        source["timedelays"] = delays

    service = TreatmentDataService()
    state = {"paths": {"ABS": str(path)}}
    preview = service.get_cleaning_view("sample", state)
    assert preview["x"] == delays
    assert [row["y"] for row in preview["traces"]] == maps.mean(axis=1).tolist()
    web = service.analyze_sam_cleaning("sample", state, 10.0, 50.0)
    batch = service.save_file_sam_cleaned_h5(path, 10.0, 50.0)
    assert web["kept_indices"] == batch["kept_indices"] == [0, 2, 4]
    assert web["removed_records"] == batch["removed_records"]
    with h5py.File(batch["output_path"], "r") as saved:
        np.testing.assert_array_equal(saved["raw_data"][:], maps)
        np.testing.assert_array_equal(saved["map_selection/included"][:], [1, 0, 1, 0, 1])
