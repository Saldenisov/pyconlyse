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


@pytest.fixture
def reads(monkeypatch):
    entries = []
    original = h5py.Dataset.__getitem__

    def track(self, index, *args, **kwargs):
        result = original(self, index, *args, **kwargs)
        if self.name in ("/raw_data", "/deleted/data"):
            entries.append((self.name, int(index)))
        return result

    monkeypatch.setattr(h5py.Dataset, "__getitem__", track)
    return entries


def test_one_scan_for_preview_analysis_threshold_changes_and_reset(tmp_path, reads):
    path = tmp_path / "series.h5"
    raw = _write(path)
    service = TreatmentDataService()
    state = _state(path)
    initial = service.get_cleaning_view("s", state)
    assert len(service.get_cleaning_view("s", state, 2)["traces"]) == 2
    for threshold in (20, 100, 30):
        result = service.analyze_sam_cleaning("s", state, 60, threshold)
        view = service.get_cleaning_view("s", state)
        if result["state_updated"]:
            assert view["current_measurements"] == result["cleaned_measurements"]
    service.reset_sam_cleaning("s", state)
    assert service.get_cleaning_view("s", state) == initial
    assert len(reads) == len(raw)
    service.analyze_sam_cleaning("s", state, 60, 30)
    assert len(reads) == len(raw)
    service.save_sam_cleaned_h5("s", state, 60, 30, "clean.h5")
    assert len(reads) == 2 * len(raw)


def test_same_size_replacement_with_preserved_time_does_not_hit(tmp_path, reads):
    import os

    path = tmp_path / "series.h5"
    raw = _write(path)
    state = _state(path)
    service = TreatmentDataService()
    previous = service.get_cleaning_view("s", state)
    again = service.get_cleaning_view("s", state)
    assert previous == again and len(reads) == len(raw)
    stat = path.stat()
    other = tmp_path / "two.h5"
    changed = _write(other, offset=100)
    os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    other.replace(path)
    updated = service.get_cleaning_view("s", state)
    assert updated["average"] == changed.mean(axis=1).mean(axis=0).tolist()
    assert len(reads) == 2 * len(raw)


def test_no_cache_for_growing_recordings_or_external_raw_data(tmp_path, reads):
    source = tmp_path / "source.h5"
    raw = _write(source)
    with h5py.File(source, "a") as f:
        f["metadata"].attrs["status"] = "recording"
    link = tmp_path / "link.h5"
    _write(link)
    with h5py.File(link, "a") as f:
        del f["raw_data"]
        f["raw_data"] = h5py.ExternalLink(source.name, "/raw_data")
    service = TreatmentDataService()
    for path in (source, link):
        for _ in range(2):
            service.get_cleaning_view("s", _state(path))
    assert len(reads) == len(raw) * 4


def test_failed_read_is_not_cached(tmp_path, monkeypatch, reads):
    path = tmp_path / "input.h5"
    raw = _write(path)
    service = TreatmentDataService()
    load = h5py.Dataset.__getitem__

    def fail(self, index, *args, **kwargs):
        if self.name == "/raw_data" and index == 2:
            raise OSError("read failed")
        return load(self, index, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(h5py.Dataset, "__getitem__", fail)
        with pytest.raises(OSError, match="read failed"):
            service.get_cleaning_view("s", _state(path))
    for _ in range(2):
        service.get_cleaning_view("s", _state(path))
    assert len(reads) == len(raw) + 2


def test_existing_selection_cannot_be_drawn_on_replaced_axes(tmp_path):
    path = tmp_path / "input.h5"
    _write(path)
    service = TreatmentDataService()
    state = _state(path)
    assert service.analyze_sam_cleaning("s", state, 90, 500)["state_updated"]
    new = tmp_path / "new.h5"
    _write(new, (4, 8, 12))
    new.replace(path)
    with pytest.raises(ValueError, match="H5 changed since SAM analysis"):
        service.get_cleaning_view("s", state)
    service.reset_sam_cleaning("s", state)
    assert len(service.get_cleaning_view("s", state)["average"]) == 12


@pytest.mark.parametrize(
    "max_bytes, max_entries, scans", [(1, 4, 5), (1 << 20, 1, 4), (1 << 20, 2, 3)]
)
def test_cache_limits_and_runtime_reset(tmp_path, reads, max_bytes, max_entries, scans):
    from treatment_cleaning_cache import CleaningProfileCache

    path = tmp_path / "input.h5"
    raw = _write(path)
    service = TreatmentDataService()
    service._cleaning_profiles = CleaningProfileCache(max_bytes, max_entries)
    for session in ("a", "a", "b", "a"):
        service.get_cleaning_view(session, _state(path))
    service.reset_runtime("a")
    service.get_cleaning_view("a", _state(path))
    assert len(reads) == scans * len(raw)


def test_overlapping_views_share_one_read_and_reset_discards_inflight_result(
    tmp_path, reads, monkeypatch
):
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event

    import treatment_cleaning_cache as cache
    import treatment_read_cache

    path = tmp_path / "input.h5"
    raw = _write(path)
    service = TreatmentDataService()
    started, release, joined = Event(), Event(), Event()
    read = cache.read_h5_traces

    class WaitingFuture(Future):
        def result(self, *args, **kwargs):
            joined.set()
            return super().result(*args, **kwargs)

    def pause(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return read(*args, **kwargs)

    monkeypatch.setattr(treatment_read_cache, "Future", WaitingFuture)
    monkeypatch.setattr(cache, "read_h5_traces", pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(service.get_cleaning_view, "s", _state(path))
        try:
            assert started.wait(5)
            second = pool.submit(service.get_cleaning_view, "s", _state(path))
            assert joined.wait(5)
            service.reset_runtime()
        finally:
            release.set()
        assert first.result() == second.result()
    assert len(reads) == len(raw)
    service.get_cleaning_view("s", _state(path))
    assert len(reads) == 2 * len(raw)


@pytest.mark.parametrize("excluded", [False, True])
def test_smb_restore_publishes_only_if_selection_changed(tmp_path, excluded):
    from unittest.mock import Mock

    import treatment_api_cleaning_routes

    path = tmp_path / "cached.h5"
    raw = _write(path)
    with h5py.File(path, "a") as source:
        included = np.ones(len(raw), dtype=bool)
        included[1] = not excluded
        source["map_selection/included"] = included

    origin = "smb://test/data/sample.h5"
    api = Mock(Path=Path)
    api._current_session_id.return_value = "s"
    api.session_store.snapshot.return_value = {
        **_state(path),
        "path_sources": {"ABS": origin},
    }
    api._active_assignable_data_type.return_value = "ABS"
    api._path_suffix.return_value = ".h5"
    api.is_smb_path.return_value = True
    api._cache_assignable_source.return_value = {"cached_path": str(path)}
    api.treatment_service = TreatmentDataService()
    api._session_payload.return_value = {}
    api._json_response.side_effect = lambda payload, session: payload
    treatment_api_cleaning_routes.bind(api)
    result = api.restore_sam_cleaning()
    assert result["cleaning"]["restored"] is excluded
    assert result["cleaning_view"]["current_measurements"] == len(raw)
    if excluded:
        api.copy_local_file_to_smb_atomic.assert_called_once_with(path, origin)
    else:
        api.copy_local_file_to_smb_atomic.assert_not_called()
    with h5py.File(path, "r") as source:
        assert source["map_selection/included"][:].all()
