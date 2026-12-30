"""Disposable binary HIS fixtures: signed pixels, map selection and orientation.

These fixtures exercise the current reader's uncalibrated Other mode; they do
not substitute for qualification of vendor calibration metadata or live data.
"""
import numpy as np
import pytest

from utilities.dataio import HamamatsuFileOpener
from utilities.errors.myexceptions import NoSuchFileType


def write_his(path, pixel_code=2, maps=2):
    comment = (
        'ScalingXScalingFile="Other",ScalingXScale=1,ScalingXUnit="No unit",'
        'ScalingYScale=0.5,ScalingYUnit="ns",'
    ).encode("utf-8")
    header = bytearray(64)
    header[:2] = b"IM"
    for offset, value in [(2, len(comment)), (4, 3), (6, 2), (12, pixel_code), (14, maps)]:
        header[offset:offset + 2] = value.to_bytes(2, "little")
    dtype = {1: np.dtype("i1"), 2: np.dtype("<i2"), 3: np.dtype("<i4")}[pixel_code]
    pixels = np.array([[-1, 2, 3], [4, -5, 6]], dtype=dtype)
    content = bytes(header) + comment + pixels.tobytes()
    for index in range(1, maps):
        content += bytes(64) + (pixels + index * 10).astype(dtype).tobytes()
    path.write_bytes(content)
    return pixels.T


@pytest.mark.parametrize("pixel_code,bytes_per_point", [(1, 1), (2, 2), (3, 4)])
def test_his_preserves_signed_pixels_and_wavelength_time_orientation(tmp_path, pixel_code, bytes_per_point):
    path = tmp_path / "synthetic.his"
    expected = write_his(path, pixel_code)
    opener = HamamatsuFileOpener()
    metadata = opener.read_critical_info(path)
    assert metadata.bytes_per_point == bytes_per_point
    assert metadata.number_maps == 2
    assert metadata.scaling_xunit == "pixel"
    np.testing.assert_array_equal(metadata.wavelengths, [0, 1, 2])
    np.testing.assert_array_equal(metadata.timedelays, [0, 0.5])
    measurement, error = opener.read_map(path, 0)
    assert error == ""
    assert measurement.data.shape == (3, 2)
    np.testing.assert_array_equal(measurement.data, expected)
    np.testing.assert_array_equal(opener.read_map(path, 1)[0].data, expected + 10)
    np.testing.assert_array_equal(opener.read_map(path, -1)[0].data, expected)
    np.testing.assert_array_equal(opener.read_map(path, 20)[0].data, expected + 10)


def test_his_all_maps_and_pairs_read_the_same_disposable_frames(tmp_path):
    path = tmp_path / "synthetic.his"
    expected = write_his(path)
    opener = HamamatsuFileOpener()
    frames = list(opener.give_all_maps(path))
    pairs = list(opener.give_pair_maps(path))
    assert len(frames) == 2
    assert len(pairs) == 1
    for actual, reference in [(frames[0], expected), (frames[1], expected + 10),
                              (pairs[0][0], expected), (pairs[0][1], expected + 10)]:
        np.testing.assert_array_equal(actual.data, reference)


def test_his_missing_input_is_an_error_and_wrong_extension_is_rejected(tmp_path):
    opener = HamamatsuFileOpener()
    with pytest.raises(NoSuchFileType):
        opener.read_critical_info(tmp_path / "unsupported.txt")
    with pytest.raises(FileNotFoundError):
        opener.read_critical_info(tmp_path / "missing.his")
    with pytest.raises(OSError):
        opener.read_map(tmp_path / "missing.his")


def test_same_size_replacement_refreshes_raw_frames_and_mean(tmp_path):
    import os

    path = tmp_path / "synthetic.his"
    original = write_his(path)
    reader = HamamatsuFileOpener()
    before = reader.average_map(path)
    np.testing.assert_array_equal(before, original + 6)  # Legacy HIS offset.
    changed = tmp_path / "other.his"
    write_his(changed)
    with changed.open("r+b") as stream:
        stream.seek(-12, os.SEEK_END)
        stream.write((original.T + 50).astype("<i2").tobytes())
    os.utime(changed, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns))
    changed.replace(path)
    np.testing.assert_array_equal(reader.average_map(path), original + 26)
    np.testing.assert_array_equal(reader.read_map(path, 1)[0].data, original + 50)
    write_his(path, pixel_code=3, maps=4)
    assert reader.read_critical_info(path).number_maps == 4
    np.testing.assert_array_equal(reader.read_map(path, 3)[0].data, original + 30)


def test_his_mean_cannot_retain_reader_callback_or_caller_edits(tmp_path):
    import gc
    import weakref

    path = tmp_path / "synthetic.his"
    original = write_his(path)
    reader = HamamatsuFileOpener()
    calls = []

    def report(i, n):
        calls.append((i, n))

    first = reader.average_map(path, report)
    assert calls == [(1, 2), (2, 2)]
    first[:] = 0
    np.testing.assert_array_equal(reader.average_map(path), original + 6)
    callback_ref, reader_ref = weakref.ref(report), weakref.ref(reader)
    del report, reader
    gc.collect()
    assert callback_ref() is None
    assert reader_ref() is None


def test_his_keeps_only_last_small_mean_and_releases_it_on_eviction(tmp_path, monkeypatch):
    path = tmp_path / "synthetic.his"
    second = tmp_path / "second.his"
    original = write_his(path)
    write_his(second)
    reader = HamamatsuFileOpener()
    reads = []
    read = reader.give_all_maps

    def track(file):
        reads.append(file)
        return read(file)

    monkeypatch.setattr(reader, "give_all_maps", track)
    reader.average_map(path)[:] = 0
    np.testing.assert_array_equal(reader.average_map(path), original + 6)
    reader.average_map(second)
    reader.average_map(path)
    assert reads == [path, second, path]
    monkeypatch.setattr(reader, "MAX_MEAN_BYTES", 1)
    reader.average_map(second)
    reader.average_map(second)
    assert reads[-2:] == [second, second]


def test_changing_his_during_averaging_is_never_cached(tmp_path):
    path = tmp_path / "synthetic.his"
    original = write_his(path)
    reader = HamamatsuFileOpener()

    def alter(i, n):
        if i == n:
            with path.open("ab") as stream:
                stream.write(b"changed")

    with pytest.raises(ValueError, match="changed"):
        reader.average_map(path, alter)
    np.testing.assert_array_equal(reader.average_map(path), original + 6)


@pytest.mark.parametrize("pairs", [True, False])
def test_one_stream_per_pass_and_independent_frames(tmp_path, monkeypatch, pairs):
    import builtins

    path = tmp_path / "synthetic.his"
    original = write_his(path, maps=5)
    reader = HamamatsuFileOpener()
    reader.read_critical_info(path)
    opened = []
    real_open = builtins.open

    def track(name, *args, **kwargs):
        stream = real_open(name, *args, **kwargs)
        if name == path:
            opened.append(stream)
        return stream

    monkeypatch.setattr(builtins, "open", track)
    if pairs:
        frames = [frame for pair in reader.give_pair_maps(path) for frame in pair]
    else:
        frames = list(reader.give_all_maps(path))
    assert len(opened) == 1
    assert opened[0].closed
    assert len(frames) == (6 if pairs else 5)
    for index, frame in enumerate(frames):
        np.testing.assert_array_equal(frame.data, original + min(4, index) * 10)
        frame.data[:] = -1
    iterator = reader.give_all_maps(path)
    next(iterator)
    iterator.close()
    assert opened[-1].closed


def test_truncated_last_frame_aborts_sequential_read(tmp_path):
    path = tmp_path / "synthetic.his"
    write_his(path, maps=4)
    path.write_bytes(path.read_bytes()[:-2])
    reader = HamamatsuFileOpener()
    with pytest.raises(ValueError, match="4"):
        list(reader.give_all_maps(path))
    assert reader.read_map(path, 3)[0] is False
    write_his(path, maps=4)
    assert len(list(reader.give_all_maps(path))) == 4
