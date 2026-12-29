"""Cleaning I/O is proportional to the changed input, not to the viewer count."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")
BACKEND = Path(__file__).resolve().parents[2] / "web/backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_service import TreatmentDataService
from utilities.dataio import H5Opener


def _write(path, shape=(8, 15, 6), offset=10):
    pixels = np.arange(np.prod(shape), dtype=np.uint16).reshape(shape) + offset
    with h5py.File(path, "w") as f:
        f.create_group("metadata").attrs["time_scale"] = "us"
        f["timedelays"] = np.linspace(-1, 4, shape[2])
        f["wavelengths"] = np.linspace(700, 300, shape[1])
        f["raw_data"] = pixels
    return pixels


def _state(path):
    return {"paths": {"ABS": str(path)}}


def test_replacing_same_path_refreshes_axes_and_count(tmp_path):
    path = tmp_path / "test.h5"
    _write(path)
    service = TreatmentDataService()
    state = _state(path)
    assert len(service.get_cleaning_view("s", state)["x"]) == 6
    new = tmp_path / "new.h5"
    raw = _write(new, (3, 6, 9))
    new.replace(path)
    fresh = service.get_cleaning_view("s", state)
    assert fresh["x"] == np.linspace(-1, 4, 9).tolist()
    assert fresh["current_measurements"] == 3
    assert fresh["average"] == raw.mean(axis=1).mean(axis=0).tolist()


def test_refreshed_metadata_is_retained_and_cache_is_bounded():
    opener = H5Opener()
    for i in range(100):
        opener.add_critical_info(SimpleNamespace(file_path=Path(str(i))))
    replacement = SimpleNamespace(file_path=Path("0"))
    opener.add_critical_info(replacement)
    opener.add_critical_info(SimpleNamespace(file_path=Path("100")))
    assert len(opener.paths) == 100
    assert opener.paths[Path("0")] is replacement
    assert Path("1") not in opener.paths
    assert Path("100") in opener.paths
