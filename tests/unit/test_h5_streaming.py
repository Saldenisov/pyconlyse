"""Offline checks for bounded H5 access, retained map ownership and reduction order."""

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")
from utilities.dataio.h5_opener import H5Opener


def _write(path, raw, selected=None, *, transpose=False):
    with h5py.File(path, "w") as handle:
        handle["wavelengths"] = np.arange(raw.shape[1])[::-1]
        handle["timedelays"] = np.arange(raw.shape[2]) ** 2
        handle.create_dataset(
            "raw_data",
            data=raw.transpose(0, 2, 1) if transpose else raw,
            compression="gzip",
        )
        handle.create_group("metadata").attrs["description"] = "run"
        if selected is not None:
            handle.create_group("map_selection")["included"] = selected
    return path


@pytest.mark.parametrize("transpose", [True, False])
@pytest.mark.parametrize(
    "dtype", ["uint16", ">i4", "float16", "float32", ">f4", "float64", "complex64"]
)
@pytest.mark.parametrize("shape", [(3, 5), (1, 1)])
def test_average_matches_materialized_numpy(tmp_path, transpose, dtype, shape):
    rng = np.random.default_rng(128)
    raw = (rng.random((129, *shape)) * 100).astype(dtype)
    if raw.dtype.kind == "f":
        raw[6, 0, 0] = np.nan
    mask = np.arange(len(raw)) % 3 != 0
    source = _write(tmp_path / "frames.h5", raw, mask, transpose=transpose)
    for include_excluded in (False, True):
        selected = raw if include_excluded else raw[mask]
        expected = np.average(selected, axis=0)
        actual = H5Opener().average_map(source, include_excluded=include_excluded)
        assert actual.dtype == expected.dtype
        assert actual.shape == expected.shape
        assert actual.tobytes() == expected.tobytes()


def test_reads_selected_frames_only_and_closes_on_early_exit(tmp_path, monkeypatch):
    raw = np.arange(60).reshape(5, 3, 4)
    path = _write(tmp_path / "frames.h5", raw, [0, 1, 0, 1, 1], transpose=True)
    opener = H5Opener()
    reads = []
    getitem = h5py.Dataset.__getitem__
    asarray = h5py.Dataset.__array__

    def observe(dataset, key, *args, **kwargs):
        if dataset.name == "/raw_data":
            assert isinstance(key, int)
            reads.append(key)
        return getitem(dataset, key, *args, **kwargs)

    def prevent_stack(dataset, *args, **kwargs):
        assert dataset.name != "/raw_data", "whole detector cube was read"
        return asarray(dataset, *args, **kwargs)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", observe)
    monkeypatch.setattr(h5py.Dataset, "__array__", prevent_stack)
    stream = opener.give_all_maps(path)
    first = next(stream)
    assert reads == [1]
    stream.close()
    with h5py.File(path, "r+") as check:
        assert len(check["raw_data"]) == 5
    reads.clear()
    result = opener.average_map(path)
    assert reads == [1, 3, 4]
    np.testing.assert_array_equal(result, raw[[1, 3, 4]].mean(axis=0))
    assert first.original_index == 1
    np.testing.assert_array_equal(first.data, raw[1])
    assert [
        m.original_index for m in opener.give_all_maps(path, include_excluded=True)
    ] == list(range(5))


def test_legacy_indices_and_map_ownership_survive_later_reads(tmp_path):
    raw = np.arange(24).reshape(2, 3, 4)
    path = _write(tmp_path / "legacy.h5", raw)
    with h5py.File(path, "a") as handle:
        handle["metadata"].attrs.update(kept_indices=[1, 4], original_measurements=6)
    opener = H5Opener()
    first, second = opener.give_all_maps(path)
    assert (first.original_index, second.original_index) == (1, 4)
    assert first.original_measurements == 6
    assert not np.shares_memory(first.data, second.data)
    assert first.data.base is None or first.data.base.nbytes == first.data.nbytes
    np.testing.assert_array_equal(first.data, raw[0])
    single, _ = opener.read_map(path, 1)
    assert single.original_index == second.original_index
    assert single.comments == second.comments == "run"
    with pytest.raises(ValueError, match="Legacy H5"):
        opener.average_map(path, include_excluded=True)


def test_empty_selection_and_square_frame_convention(tmp_path):
    raw = np.arange(18).reshape(2, 3, 3)
    path = _write(tmp_path / "empty.h5", raw, [False, False])
    opener = H5Opener()
    assert not list(opener.give_all_maps(path))
    with pytest.raises(ValueError, match="excludes every map"):
        opener.average_map(path)
    np.testing.assert_array_equal(
        opener.average_map(path, include_excluded=True), raw.mean(axis=0).T
    )
