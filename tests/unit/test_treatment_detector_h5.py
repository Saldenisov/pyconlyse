"""Offline VD2 detector conversion and readback contracts."""

import sys
import weakref
from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")
BACKEND = Path(__file__).resolve().parents[2] / "web/backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_detector_h5 import (
    copy_verified_maps,
    create_raw_dataset,
    write_float_map,
)
from treatment_service import TreatmentDataService
from utilities.dataio import H5Opener


def capture(path, raw, *, signed=True, transpose=False):
    with h5py.File(path, "w") as f:
        nw, nt = raw.shape[1:][::-1] if transpose else raw.shape[1:]
        f["wavelengths"] = np.linspace(600, 400, nw, dtype="f4")
        f["timedelays"] = np.linspace(-1, 2, nt)
        f["timedelays"].attrs["unit"] = "us"
        f["raw_data"] = raw
        f["raw_data"].attrs["sensor"] = "detector"
        if signed:
            f["raw_sha256"] = np.array(
                [sha256(m).hexdigest().encode() for m in raw], dtype="S64"
            )
        f.create_group("metadata").attrs["description"] = "test"


def test_reuse_one_detector_buffer_across_digest_blocks(tmp_path):
    raw = np.arange(1025 * 6, dtype=">u2").reshape(-1, 3, 2)
    src = tmp_path / "input.h5"
    capture(src, raw)
    seen = []
    progress = []

    def check(i, frame):
        if seen:
            assert frame is seen[0]()
        seen.append(weakref.ref(frame))
        assert np.array_equal(frame, raw[i])

    with h5py.File(src, "r") as source, h5py.File(tmp_path / "output.h5", "w") as dest:
        copy_verified_maps(
            source,
            dest,
            len(raw),
            check=check,
            progress=lambda n, total: progress.append((n, total)),
        )
        assert dest["raw_data"][:].tobytes() == raw.tobytes()
        assert dest["raw_data"].dtype == raw.dtype
        assert dest["wavelengths"].dtype == np.dtype("f4")
    assert len(seen) == len(raw) and seen[0]() is None
    assert progress == [(i + 1, len(raw)) for i in range(len(raw))]


@pytest.mark.parametrize("signed", [True, False])
@pytest.mark.parametrize(
    "shape,transpose", [((5, 3), False), ((5, 3), True), ((4, 4), True)]
)
@pytest.mark.parametrize("in_place", [True, False])
def test_one_source_open_preserves_detector_maps(
    tmp_path, monkeypatch, signed, shape, transpose, in_place
):
    raw = np.arange(6 * np.prod(shape), dtype="u2").reshape(6, *shape)
    src = tmp_path / "input.h5"
    output = src if in_place else tmp_path / "output.h5"
    capture(src, raw, signed=signed, transpose=transpose)
    before = [m.data for m in H5Opener().give_all_maps(src)]
    opened = []
    calls = []
    original = h5py.File

    def counted(path, *args, **kwargs):
        if Path(path) == src:
            opened.append(path)
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(h5py, "File", counted)
        TreatmentDataService().convert_file_to_h5(
            src, output, lambda i, count: calls.append((i, count))
        )
    assert opened == [src]
    assert calls == [(i + 1, 6) for i in range(6)]
    after = [m.data for m in H5Opener().give_all_maps(output)]
    np.testing.assert_array_equal(after, before)
    with h5py.File(output) as f:
        data = f["raw_data"]
        assert data.shuffle and data.chunks[0] == 1
        assert data.compression == "gzip" and data.compression_opts == 4
        assert data.attrs["sensor"] == "detector"
        assert f["timedelays"].attrs["unit"] == "us"
        if signed:
            assert data.dtype == raw.dtype and data[:].tobytes() == raw.tobytes()
            assert [sha256(frame).hexdigest().encode() for frame in data] == list(
                f["raw_sha256"][:]
            )
        else:
            assert data.dtype == np.dtype(float)
            assert "raw_sha256" not in f


@pytest.mark.parametrize(
    "failure", ["digest", "counts", "axes", "selection", "revision", "cancel"]
)
def test_failed_copy_is_never_published(tmp_path, monkeypatch, failure):
    import treatment_h5_conversion as conversion

    src = tmp_path / "input.h5"
    dest = tmp_path / "previous.h5"
    dest.write_bytes(b"previous")
    capture(src, np.arange(6 * 5 * 4, dtype="u2").reshape(6, 5, 4))
    with h5py.File(src, "a") as f:
        if failure == "digest":
            f["raw_data"][4, 1, 1] = 672
        elif failure == "counts":
            del f["raw_sha256"]
            f["raw_sha256"] = np.array([b"missing"])
        elif failure == "axes":
            del f["wavelengths"]
            f["wavelengths"] = [401.0, 402.0]
        elif failure == "selection":
            f["map_selection/included"] = [False, True]
    before = src.read_bytes()

    def progress(i, total):
        if i == total:
            if failure == "revision":
                monkeypatch.setattr(
                    conversion, "_file_revision", lambda path: ("updated",)
                )
            if failure == "cancel":
                raise ValueError("cancelled")

    with pytest.raises(
        ValueError, match="digest|counts|axes|included|source H5 changed|cancelled"
    ):
        TreatmentDataService().convert_file_to_h5(src, dest, progress)
    assert src.read_bytes() == before and dest.read_bytes() == b"previous"
    assert set(tmp_path.iterdir()) == {src, dest}


def test_excluded_corrupted_frame_also_blocks_publication(tmp_path):
    src = tmp_path / "input.h5"
    capture(src, np.arange(60, dtype="u2").reshape(3, 5, 4))
    with h5py.File(src, "a") as f:
        f["map_selection/included"] = [True, False, True]
        f["raw_data"][1, 0, 0] = 50
    with pytest.raises(ValueError, match="frame 1"):
        TreatmentDataService().convert_file_to_h5(src, tmp_path / "new.h5")
    assert list(tmp_path.iterdir()) == [src]


@pytest.mark.parametrize("transpose", [False, True])
@pytest.mark.parametrize("square", [False, True])
def test_large_dat_converts_once_without_requesting_a_writable_map(
    tmp_path, monkeypatch, transpose, square
):
    path = tmp_path / "input.dat"
    out = tmp_path / "output.h5"
    height, width = 17, 17 if square else 13
    matrix = np.zeros((height + 1, width + 1))
    matrix[0, 1:] = np.linspace(-1, 1, width)
    matrix[1:, 0] = np.linspace(600, 400, height)
    matrix[1:, 1:] = np.arange(height * width).reshape(height, width)
    matrix[2, 4] = np.nan
    np.savetxt(path, matrix.T if transpose else matrix)
    service = TreatmentDataService()
    reader = service._get_opener(path)
    monkeypatch.setattr(reader, "_max_table_bytes", 1)
    monkeypatch.setattr(
        reader, "read_map", lambda *args: pytest.fail("unwanted writable copy")
    )
    read = np.loadtxt
    seen = []

    def track(*args, **kwargs):
        seen.append(args[0])
        return read(*args, **kwargs)

    monkeypatch.setattr(np, "loadtxt", track)
    progress = []
    service.convert_file_to_h5(path, out, lambda i, total: progress.append((i, total)))
    assert seen == [path] and progress == [(1, 1)]
    assert reader._last_table is None
    measurement = H5Opener().read_map(out)[0]
    np.testing.assert_equal(measurement.data, matrix[1:, 1:])
    np.testing.assert_equal(measurement.wavelengths, matrix[1:, 0])
    np.testing.assert_equal(measurement.timedelays, matrix[0, 1:])


@pytest.mark.parametrize("dtype", ["u2", "<i4", ">u4", "i8", "f4", "f8"])
def test_chunk_cast_matches_numpy_across_strides(tmp_path, dtype):
    rng = np.random.default_rng(42)
    values = rng.uniform(-5, 6, (140, 509))
    if dtype.startswith("f"):
        values.ravel()[:4] = [np.nan, -0.0, np.inf, -np.inf]
    else:
        values = rng.integers(
            np.iinfo(dtype).min,
            np.iinfo(dtype).max,
            size=values.shape,
            dtype=np.dtype(dtype).newbyteorder("="),
        )
    plane = values.astype(dtype)
    with h5py.File(tmp_path / "out.h5", "w") as f:
        for i, frame in enumerate([plane, plane.T, plane[::-1, ::-1]]):
            data = create_raw_dataset(f.create_group(str(i)), 1, frame.shape)
            write_float_map(data, 0, frame)
            assert data[0].tobytes() == np.asarray(frame, dtype=float).tobytes()
