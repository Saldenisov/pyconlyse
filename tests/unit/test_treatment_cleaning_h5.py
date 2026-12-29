"""Map selection, raw-frame lifetime and publication in Data Treatment."""

import sys
import weakref
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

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


@pytest.mark.parametrize("partial", [False, True])
def test_failed_mask_write_keeps_previous_selection_and_metadata(
    tmp_path, monkeypatch, partial
):
    path = tmp_path / "run.h5"
    _archive(path)
    original = [True, False, True, False]
    _selection(path, original)
    old = h5py.Dataset.__setitem__

    def fail(self, *args):
        if self.name == "/map_selection/included" and args[-1] is True:
            if partial:
                old(self, slice(0, 2), True)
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


def _legacy(path, kept=(0, 2, 4, 5), deleted=(3, 1)):
    raw = _archive(path)
    lost = raw[:2] + 200
    with h5py.File(path, "a") as f:
        f.attrs["project"] = "air"
        f["metadata"].attrs["original_measurements"] = 6
        if kept is not None:
            f["metadata"].attrs["kept_indices"] = kept
        f["metadata/voice_note"] = [25, 30]
        f["wavelengths"].attrs["unit"] = "nm"
        f["deleted/data"] = lost
        f["deleted"].attrs["indices"] = deleted
        f["deleted"].attrs["records_json"] = '[{"index":3}]'
    return np.stack((raw[0], lost[1], raw[1], lost[0], raw[2], raw[3]))


@pytest.mark.parametrize("kept", [(0, 2, 4, 5), None])
def test_legacy_restore_in_original_order_with_one_map_reads(
    tmp_path, monkeypatch, kept
):
    path = tmp_path / "old.h5"
    expected = _legacy(path, kept)
    original = h5py.Dataset.__array__

    def no_cube(self, *args, **kwargs):
        assert self.name not in ("/raw_data", "/deleted/data")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(h5py.Dataset, "__array__", no_cube)
    result = TreatmentDataService().restore_cleaned_h5_file(path)
    assert result["restored_measurements"] == 2
    assert result["previous_deleted_records"] == [{"index": 3}]
    with h5py.File(path) as f:
        assert f["raw_data"].dtype == np.float64
        np.testing.assert_array_equal(f["raw_data"][:], expected)
        assert f.attrs["project"] == "air"
        assert f["wavelengths"].attrs["unit"] == "nm"
        assert f["metadata/voice_note"][:].tolist() == [25, 30]
        assert f["metadata"].attrs["kept_indices"].tolist() == list(range(6))
        assert f["map_selection/included"][:].all()
        assert "deleted" not in f


@pytest.mark.parametrize(
    ("kept", "deleted"),
    [
        ((0, 1, 4, 5), (3, 1)),
        ((0, 2, 4, 5), (3, 3)),
        ((0, 2, 4, 5), (3,)),
        ((0, 2, 4), (3, 1)),
        ((0, 2, 4, 5), (3, 6)),
        (None, (-1, 1)),
    ],
)
def test_legacy_does_not_replace_archive_if_indices_would_lose_a_map(
    tmp_path, kept, deleted
):
    path = tmp_path / "old.h5"
    _legacy(path, kept, deleted)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="indices"):
        TreatmentDataService().restore_cleaned_h5_file(path)
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


def test_sam_in_place_save_cannot_overwrite_replaced_source(tmp_path, monkeypatch):
    path = tmp_path / "active.h5"
    maps = _archive(path)
    replacement = tmp_path / "new.h5"
    _archive(replacement, 12)
    replaced = replacement.read_bytes()
    write = TreatmentDataService._write_map_selection

    def swap(*args, **kwargs):
        write(*args, **kwargs)
        replacement.replace(path)

    monkeypatch.setattr(
        TreatmentDataService, "_write_map_selection", staticmethod(swap)
    )
    with pytest.raises(ValueError, match="changed"):
        _save(path, path, [SimpleNamespace(data=data) for data in maps])
    assert path.read_bytes() == replaced
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("operation", ["analysis", "save"])
@pytest.mark.parametrize("reset", ["session", "cleaning", "new_analysis"])
def test_slow_sam_releases_service_lock_and_rejects_stale_results(
    tmp_path, monkeypatch, operation, reset
):
    path = tmp_path / "current.h5"
    _archive(path)
    state = _session(path)
    service = TreatmentDataService()
    compute = service._compute_sam_cleaning

    def interleave(*args, **kwargs):
        assert service._lock.acquire(blocking=False), "calculation holds global lock"
        service._lock.release()
        assert service.runtime_status("other")["cleaning_ready"] is False
        result = compute(*args, **kwargs)
        if reset == "session":
            service.reset_runtime("s")
        elif reset == "cleaning":
            service.reset_sam_cleaning("s", state)
        else:
            monkeypatch.setattr(service, "_compute_sam_cleaning", compute)
            service.analyze_sam_cleaning("s", state, 89, 499)
        return result

    monkeypatch.setattr(service, "_compute_sam_cleaning", interleave)
    with pytest.raises(ValueError, match="superseded"):
        if operation == "save":
            service.save_sam_cleaned_h5("s", state, 90, 500, "stale.h5")
        else:
            service.analyze_sam_cleaning("s", state, 90, 500)
    assert service.runtime_status("s")["cleaning_ready"] is (reset == "new_analysis")
    assert not (tmp_path / "stale.h5").exists()


@pytest.mark.parametrize("signed", [False, True])
@pytest.mark.parametrize("shape", [(3, 5), (5, 3), (3, 3)])
def test_h5_session_round_trip_preserves_detector_orientation(tmp_path, signed, shape):
    path = tmp_path / "series.h5"
    raw = np.arange(4 * shape[0] * shape[1], dtype=np.uint16).reshape(4, *shape) + 10
    with h5py.File(path, "w") as f:
        f["timedelays"] = [0.0, 0.25, 0.5]
        f["wavelengths"] = np.linspace(690, 500, raw.shape[1] * raw.shape[2] // 3)
        f["raw_data"] = raw
        if signed:
            f["raw_sha256"] = np.array(
                [sha256(m).hexdigest().encode() for m in raw], dtype="S64"
            )
    service = TreatmentDataService()
    state = _session(path)
    original = service.get_cleaning_view("fresh", state)
    summary = service.analyze_sam_cleaning("test", state, 90, 500)
    assert summary["cleaned_measurements"] == 4
    for _ in range(2):
        service.save_sam_cleaned_h5("test", state, 90, 500)
        updated = service.get_cleaning_view("fresh", state)
        assert updated["traces"] == original["traces"]
        with h5py.File(path) as f:
            if signed:
                assert f["raw_data"][:].tobytes() == raw.tobytes()
                assert len(f["raw_sha256"]) == 4


def test_session_keeps_no_detector_maps_and_exports_same_selection(
    tmp_path, monkeypatch
):
    path = tmp_path / "active.h5"
    maps = _archive(path, 32)
    service = TreatmentDataService()
    state = _session(path)
    refs = []
    read = h5py.Dataset.__getitem__

    def observe(self, key, *args, **kwargs):
        data = read(self, key, *args, **kwargs)
        if self.name == "/raw_data":
            refs.append(weakref.ref(data))
        return data

    with monkeypatch.context() as patch:
        patch.setattr(h5py.Dataset, "__getitem__", observe)
        summary = service.analyze_sam_cleaning("test", state, 50, 45)
    assert summary["cleaned_measurements"] > 0 and summary["removed_measurements"] > 0
    assert len(refs) == len(maps)
    assert not any(ref() is not None for ref in refs)
    kept = summary["kept_indices"]
    with monkeypatch.context() as patch:
        _block_cube_reads(patch)
        view = service.get_cleaning_view("test", state)
    assert [t["y"] for t in view["traces"]] == maps[kept].mean(axis=1).tolist()
    assert view["cleaned_state"] and view["original_measurements"] == 32
    service.save_sam_cleaned_h5("test", state, 50, 45, "export")
    with h5py.File(tmp_path / "export.h5") as h:
        assert np.flatnonzero(h["map_selection/included"][:]).tolist() == kept
        np.testing.assert_array_equal(h["raw_data"][:], maps)


@pytest.mark.parametrize("change", ["pixel", "calibration", "removed"])
def test_cached_sam_selection_cannot_be_applied_to_changed_source(tmp_path, change):
    path = tmp_path / "sample.h5"
    target = tmp_path / "export.h5"
    target.write_bytes(b"old")
    _archive(path)
    service = TreatmentDataService()
    state = _session(path)
    service.analyze_sam_cleaning("test", state, 90, 200)
    if change == "removed":
        path.unlink()
    else:
        with h5py.File(path, "a") as f:
            if change == "pixel":
                f["raw_data"][1, 1, 1] += 1
            else:
                f["timedelays"][0] += 1
    with pytest.raises(ValueError, match="changed|unavailable"):
        service.save_sam_cleaned_h5("test", state, 90, 200, "export.h5")
    assert target.read_bytes() == b"old"


def test_repeated_sam_save_after_in_place_legacy_migration(tmp_path):
    path = tmp_path / "old.h5"
    maps = _legacy(path, kept=None)
    service = TreatmentDataService()
    state = _session(path)
    summary = service.analyze_sam_cleaning("test", state, 90, 500)
    assert summary["source_includes_deleted_measurements"]
    for _ in range(2):
        service.save_sam_cleaned_h5("test", state, 90, 500)
        with h5py.File(path) as f:
            np.testing.assert_array_equal(f["raw_data"][:], maps)
            assert "deleted" not in f
            assert f["metadata/voice_note"][:].tolist() == [25, 30]


def _session(path):
    return {"paths": {"ABS": str(path)}}


@pytest.mark.parametrize("transpose", [True, False])
@pytest.mark.parametrize("dtype", ["uint16", "float32", "float64"])
def test_h5_preview_reads_one_map_including_excluded_frames(
    tmp_path, monkeypatch, transpose, dtype
):
    path = tmp_path / "test.h5"
    maps = _archive(path, 32).astype(dtype)
    if dtype.startswith("float"):
        maps = np.random.default_rng(42).normal(size=maps.shape).astype(dtype)
    with h5py.File(path, "a") as f:
        del f["raw_data"]
        f["raw_data"] = maps.transpose(0, 2, 1) if transpose else maps
    _selection(path, [False, True] * 16)
    seen = []
    getitem = h5py.Dataset.__getitem__

    def observe(self, key, *args, **kw):
        if self.name == "/raw_data":
            assert isinstance(key, (int, np.integer))
            assert not any(ref() is not None for ref in seen)
        data = getitem(self, key, *args, **kw)
        if self.name == "/raw_data":
            seen.append(weakref.ref(data))
        return data

    monkeypatch.setattr(h5py.Dataset, "__getitem__", observe)
    view = TreatmentDataService().get_cleaning_view(
        "sample", _session(path), trace_limit=2
    )
    assert len(seen) == len(maps)
    assert not any(ref() is not None for ref in seen)
    expected = maps.astype(float).mean(axis=1)
    assert view["average"] == expected.mean(axis=0).tolist()
    assert [t["y"] for t in view["traces"]] == expected[[0, -1]].tolist()
    assert view["current_measurements"] == 32
    assert view["x"] == [0.1, 0.3, 0.7]


def test_preview_restores_implicit_legacy_indices_without_changing_original(tmp_path):
    path = tmp_path / "legacy.h5"
    raw = _legacy(path, kept=None)
    before = path.read_bytes()
    view = TreatmentDataService().get_cleaning_view("sample", _session(path))
    assert view["includes_deleted_measurements"]
    assert [t["y"] for t in view["traces"]] == raw.mean(axis=1).tolist()
    assert before == path.read_bytes()


def _save(source, target, maps, **extra):
    info = SimpleNamespace(
        wavelengths=np.linspace(600, 400, 5),
        timedelays=[0.1, 0.3, 0.7],
        scaling_yunit="us",
    )
    TreatmentDataService._write_cleaned_h5(
        target,
        info,
        kept_measurements=[maps[3], maps[0]],
        removed_measurements=[maps[2], maps[1]],
        original_file_path=source,
        original_measurements=4,
        angle_threshold=20,
        surface_threshold=15,
        kept_indices=[3, 0],
        removed_indices=[2, 1],
        **extra,
    )


def test_save_streams_complete_raw_archive_without_retaining_converted_maps(tmp_path):
    refs = []

    class Frame:
        def __init__(self, index):
            self.index = index

        @property
        def data(self):
            assert not any(ref() is not None for ref in refs)
            data = np.full((3, 5), self.index, dtype=float).T
            refs.append(weakref.ref(data))
            return data

    path = tmp_path / "cleaned.h5"
    _save(tmp_path / "camera.his", path, [Frame(i) for i in range(4)])
    with h5py.File(path) as f:
        assert f["raw_data"].dtype == np.float64
        assert f["raw_data"].compression == "gzip"
        assert f["raw_data"].shuffle and f["raw_data"].chunks[0] == 1
        assert f["raw_data"][:, 0, 0].tolist() == [0, 1, 2, 3]
        assert f["map_selection/included"][:].tolist() == [True, False, False, True]


@pytest.mark.parametrize("in_place", [True, False])
def test_sam_preserves_capture_context_and_frame_evidence(tmp_path, in_place):
    source = tmp_path / "source.h5"
    target = source if in_place else tmp_path / "clean.h5"
    raw = _archive(source)
    with h5py.File(source, "a") as f:
        f["raw_sha256"] = np.array(
            [sha256(m).hexdigest().encode() for m in raw], dtype="S64"
        )
        f["metadata/voice_note"] = [1, 2, 3]
        f["metadata"].attrs["configuration"] = '{"gain":10}'
        f["timedelays"].attrs["unit"] = "us"
        f["beam_on"] = [1, 0, 1, 0]
        f["oscilloscope/C2/samples"] = np.array([5, 4, 0])
        f["bruit"] = h5py.ExternalLink("bruit.h5", "/")
    original = source.read_bytes()
    _save(source, target, [SimpleNamespace(data=data) for data in raw])
    if not in_place:
        assert source.read_bytes() == original
    with h5py.File(target) as f:
        assert f["metadata/voice_note"][:].tolist() == [1, 2, 3]
        assert f["metadata"].attrs["configuration"] == '{"gain":10}'
        assert f["timedelays"].attrs["unit"] == "us"
        assert f["oscilloscope/C2/samples"][:].tolist() == [5, 4, 0]
        assert f.get("bruit", getlink=True).filename == "bruit.h5"
        assert f["raw_data"].dtype == raw.dtype
        assert f["raw_data"].shuffle
        assert f["raw_data"][:].tobytes() == raw.tobytes()
        for frame, digest in zip(f["raw_data"], f["raw_sha256"]):
            assert sha256(frame).hexdigest().encode() == digest


@pytest.mark.parametrize("failure", ["shape", "commit", "digest", "stale"])
def test_failed_cleaned_save_never_replaces_original(tmp_path, monkeypatch, failure):
    path = tmp_path / "old.h5"
    raw = _archive(path)
    maps = [SimpleNamespace(data=data) for data in raw]
    if failure == "shape":
        maps[2].data = raw[2, :1]
    if failure == "commit":

        def fail(*args, **kwargs):
            raise OSError("no space")

        monkeypatch.setattr(TreatmentDataService, "_write_map_selection", fail)
    if failure in ("digest", "stale"):
        with h5py.File(path, "a") as f:
            f["raw_sha256"] = np.array(
                [sha256(m).hexdigest().encode() for m in raw], dtype="S64"
            )
            if failure == "digest":
                f["raw_sha256"][3] = b"invalid"
            else:
                maps[0].data = raw[0] + 1
    original = path.read_bytes()
    with pytest.raises((ValueError, OSError)):
        _save(path, path, maps)
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_legacy_failed_restore_leaves_original_intact(tmp_path, monkeypatch):
    path = tmp_path / "old.h5"
    _legacy(path)
    before = path.read_bytes()
    service = TreatmentDataService()

    def fail(*args, **kwargs):
        assert path.read_bytes() == before
        raise OSError("no space")

    monkeypatch.setattr(service, "_write_map_selection", fail)
    with pytest.raises(OSError, match="no space"):
        service.restore_cleaned_h5_file(path)
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]
