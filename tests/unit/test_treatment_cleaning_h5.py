"""Map selection, raw-frame lifetime and publication in Data Treatment."""

import sys
from pathlib import Path

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")
BACKEND = Path(__file__).resolve().parents[2] / "web/backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_service import TreatmentDataService


def _archive(path, count=4):
    raw = np.arange(count * 15, dtype="uint16").reshape(count, 5, 3)
    with h5py.File(path, "w") as f:
        f.create_dataset("raw_data", data=raw, compression="gzip")
        f["wavelengths"] = np.linspace(600, 400, 5)
        f["timedelays"] = [0.1, 0.3, 0.7]
        f.create_group("metadata").attrs["time_scale"] = "us"
    return raw


def _selection(path, mask):
    with h5py.File(path, "r+") as f:
        group = f.create_group("map_selection")
        group.attrs["method"] = "sam"
        group.attrs["records_json"] = '[{"index":1}]'
        group.attrs["sam_angle_threshold"] = 20.0
        data = group.create_dataset("included", data=mask, compression="gzip")
        data.attrs["operator"] = "test"


def _block_cube_reads(monkeypatch):
    def intercept(method):
        original = getattr(h5py.Dataset, method)

        def checked(self, *args, **kwargs):
            if self.name in ("/raw_data", "/deleted/data"):
                pytest.fail(f"{method} read {self.name} during metadata-only restore")
            return original(self, *args, **kwargs)

        monkeypatch.setattr(h5py.Dataset, method, checked)

    for name in ("__array__", "__getitem__", "read_direct"):
        intercept(name)


@pytest.mark.parametrize("mask", [None, [True] * 4, [True, False, True, False]])
def test_restore_never_loads_detector_pixels_for_selection_or_noop(
    tmp_path, monkeypatch, mask
):
    path = tmp_path / "run.h5"
    raw = _archive(path)
    if mask is not None:
        _selection(path, mask)
    before = path.read_bytes()
    with monkeypatch.context() as patch:
        _block_cube_reads(patch)
        result = TreatmentDataService().restore_cleaned_h5_file(path)
    count = mask.count(False) if mask else 0
    assert result["restored_measurements"] == count
    assert result["current_measurements"] == result["original_measurements"] == 4
    if not count:
        assert path.read_bytes() == before
        return
    assert result["previous_removed_records"] == [{"index": 1}]
    with h5py.File(path) as f:
        np.testing.assert_array_equal(f["raw_data"][:], raw)
        mask = f["map_selection/included"]
        assert mask[:].all() and mask.compression == "gzip"
        assert mask.attrs["operator"] == "test"
        assert "sam_angle_threshold" not in f["map_selection"].attrs
        assert f["metadata"].attrs["restored_excluded_measurements"] == 2


def test_bad_mask_is_rejected_without_writing(tmp_path):
    path = tmp_path / "run.h5"
    _archive(path)
    _selection(path, [True, False])
    before = path.read_bytes()
    with pytest.raises(ValueError, match="does not match raw_data"):
        TreatmentDataService().restore_cleaned_h5_file(path)
    assert path.read_bytes() == before


def test_failed_mask_write_keeps_previous_selection_and_metadata(tmp_path, monkeypatch):
    path = tmp_path / "run.h5"
    _archive(path)
    original = [True, False, True, False]
    _selection(path, original)
    old = h5py.Dataset.__setitem__

    def fail(self, *args):
        if self.name == "/map_selection/included":
            raise OSError("no space")
        return old(self, *args)

    monkeypatch.setattr(h5py.Dataset, "__setitem__", fail)
    with pytest.raises(OSError, match="no space"):
        TreatmentDataService().restore_cleaned_h5_file(path)
    with h5py.File(path) as f:
        assert f["map_selection/included"][:].tolist() == original
        assert f["map_selection"].attrs["method"] == "sam"
        assert f["map_selection"].attrs["sam_angle_threshold"] == 20.0
        assert set(f["metadata"].attrs) == {"time_scale"}


def test_failed_metadata_update_restores_mask_and_attributes(tmp_path, monkeypatch):
    path = tmp_path / "run.h5"
    _archive(path)
    original = [True, False, True, False]
    _selection(path, original)
    old = h5py.AttributeManager.__setitem__

    def fail(self, key, value):
        if key == "method" and value == "restore":
            raise OSError("metadata write")
        return old(self, key, value)

    monkeypatch.setattr(h5py.AttributeManager, "__setitem__", fail)
    with pytest.raises(OSError, match="metadata write"):
        TreatmentDataService().restore_cleaned_h5_file(path)
    with h5py.File(path) as f:
        assert f["map_selection/included"][:].tolist() == original
        assert f["map_selection"].attrs["method"] == "sam"
        assert set(f["metadata"].attrs) == {"time_scale"}
