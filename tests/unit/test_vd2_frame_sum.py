"""Reduction order and HDF5 requests for VD2 dark and fluorescence maps."""

import h5py
import numpy as np
import pytest
from utilities.dataio import vd2_frame_sum as sums


@pytest.mark.parametrize("dtype", [np.uint16, np.float32, np.float64])
@pytest.mark.parametrize("group", [4, 8])
@pytest.mark.parametrize("chunks", [None, (1, 4, 5), (1, 13, 9)])
def test_mean_preserves_grouping_and_never_resplits_a_chunk(
    tmp_path, monkeypatch, group, dtype, chunks
):
    rng = np.random.default_rng(411)
    data = rng.integers(10, 300, (19, 13, 9)).astype(dtype)
    if dtype != np.uint16:
        data[0::4] = 1e17
        data[2::4] = -1e17
        data[3] = rng.standard_normal((13, 9))
    expected = np.zeros(data.shape[1:], dtype=float)
    for i in range(0, len(data), group):
        expected += data[i : i + group].sum(axis=0, dtype=np.float64)
    expected /= len(data)

    original = h5py.Dataset.__getitem__
    coverage = np.zeros(data.shape, dtype=np.uint8)
    reads = []

    def track(dataset, index):
        pixels = original(dataset, index)
        reads.append(pixels.nbytes)
        coverage[index] += 1
        if chunks:
            row = index[1]
            assert row.start % chunks[1] == 0
            assert row.stop == data.shape[1] or row.stop % chunks[1] == 0
        return pixels

    monkeypatch.setattr(sums, "_TARGET_BYTES", 512)
    with h5py.File(tmp_path / "maps.h5", "w") as handle:
        raw = handle.create_dataset("raw_data", data=data, chunks=chunks)
        monkeypatch.setattr(h5py.Dataset, "__getitem__", track)
        actual = sums.frame_mean(raw, group)
    assert actual.tobytes() == expected.tobytes()
    np.testing.assert_array_equal(coverage, 1)
    if chunks:
        assert max(reads) <= max(512, group * chunks[1] * 9 * data.dtype.itemsize)


def test_dark_cancellation_before_next_strip(tmp_path, monkeypatch):
    monkeypatch.setattr(sums, "_TARGET_BYTES", 64)
    with h5py.File(tmp_path / "partial.h5", "w") as handle:
        raw = handle.create_dataset(
            "raw_data", data=np.ones((4, 5, 3)), chunks=(1, 2, 3)
        )
        total = np.zeros(raw.shape[1:])
        assert not sums.add_frame_groups(
            raw, total, 0, 4, 4, cancelled=lambda: bool(total[0, 0])
        )
        np.testing.assert_array_equal(total[:2], 4)
        np.testing.assert_array_equal(total[2:], 0)
