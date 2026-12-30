"""Synthetic HIS conversions, exact publication, and concurrent writer failures."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))

import vd2_publication
import vd2_sequence_processing as processing
from treatment_service import TreatmentDataService
from vd2_measurement_protocol import Vd2ProtocolError

from tests.unit.test_vd2_sequence_processing import request_file


def test_publish_the_verified_file_without_another_copy(tmp_path, monkeypatch):
    request = request_file(tmp_path)
    source = Path(request.his_path)
    staged = []
    original = TreatmentDataService.convert_file_to_h5

    def track(self, path, output, **kwargs):
        result = original(self, path, output, **kwargs)
        staged.append((output, output.stat()))
        return result

    monkeypatch.setattr(TreatmentDataService, "convert_file_to_h5", track)
    result = processing.process_saved_sequence(request)
    output = Path(result["h5_path"])
    [(temporary, identity)] = staged
    assert temporary.parent == output.parent
    assert os.path.samestat(identity, output.stat())
    assert result["h5_fingerprint"] == processing.fingerprint(output)
    assert set(tmp_path.iterdir()) == {source, output}


@pytest.mark.parametrize("valid", [False, True])
def test_late_publication_verifies_winner_and_keeps_source(
    tmp_path, monkeypatch, valid
):
    request = request_file(tmp_path, "BASE")
    source = Path(request.his_path)
    target = source.with_suffix(".h5")
    publish = vd2_publication.publish_new
    winner = []

    def competing_writer(staged, output):
        assert output == target
        winner.append(staged.read_bytes() if valid else b"other writer")
        target.write_bytes(winner[0])
        publish(staged, target)

    monkeypatch.setattr(vd2_publication, "publish_new", competing_writer)
    if valid:
        result = processing.process_saved_sequence(request)
        assert result["h5_fingerprint"] == processing.fingerprint(target)
    else:
        with pytest.raises(Vd2ProtocolError, match="already exists"):
            processing.process_saved_sequence(request)
    assert target.read_bytes() == winner[0]
    assert set(tmp_path.iterdir()) == {source, target}


def test_sync_failure_leaves_only_the_original_his(tmp_path, monkeypatch):
    request = request_file(tmp_path)
    source = Path(request.his_path)
    before = source.read_bytes()

    def fail(_):
        raise OSError("failed to sync H5")

    monkeypatch.setattr(vd2_publication.os, "fsync", fail)
    with pytest.raises(OSError, match="failed to sync H5"):
        processing.process_saved_sequence(request)
    assert list(tmp_path.iterdir()) == [source]
    assert source.read_bytes() == before


@pytest.mark.parametrize("period", [200.0, 207.0])
def test_one_clock_scan_supplies_validation_and_h5(tmp_path, monkeypatch, period):
    import struct
    from dataclasses import replace

    import h5py
    import vd2_his_timing

    request = replace(request_file(tmp_path), direct_rate_hz=5)
    source = Path(request.his_path)
    binary = bytearray(source.read_bytes())
    header = bytearray(binary[:64])
    header[:2] = b"IM"
    position = 0
    for i in range(3):
        if i:
            header[2:4] = bytes(2)
        struct.pack_into("<d", header, 22, i * period)
        binary[position : position + 64] = header
        position += 64 + int.from_bytes(header[2:4], "little") + 12
    source.write_bytes(binary)
    reads = []
    read = vd2_his_timing.read_frame_timestamps_ms

    def track(path, count):
        reads.append(count)
        return read(path, count)

    monkeypatch.setattr(vd2_his_timing, "read_frame_timestamps_ms", track)
    if period == 200:
        result = processing.process_saved_sequence(request)
        with h5py.File(result["h5_path"]) as handle:
            assert handle["camera_timestamp_ms"][:].tolist() == [0, 200, 400]
    else:
        with pytest.raises(ValueError, match="Expected 200 ms"):
            processing.process_saved_sequence(request)
        assert not source.with_suffix(".h5").exists()
    assert reads == [3]
    assert source.exists()


@pytest.mark.parametrize("pixel_code", [1, 2, 3])
def test_shuffled_his_keeps_signed_frames_axes_and_type(tmp_path, pixel_code):
    import h5py
    import numpy as np

    from tests.unit.test_hamamatsu_reader import write_his

    source = tmp_path / "source.his"
    target = tmp_path / "data.h5"
    expected = write_his(source, pixel_code=pixel_code, maps=5)
    progress = []
    TreatmentDataService().convert_file_to_h5(
        source, target, progress_callback=lambda i, n: progress.append((i, n))
    )
    assert progress == [(i, 5) for i in range(1, 6)]
    with h5py.File(target) as h:
        raw = h["raw_data"]
        assert raw.dtype == np.float64 and raw.shuffle
        assert raw.compression == "gzip" and raw.compression_opts == 4
        assert raw.chunks[0] == 1
        for i in range(5):
            np.testing.assert_array_equal(raw[i], expected + 10 * i)


def test_truncated_his_keeps_existing_h5_intact(tmp_path):
    source = Path(request_file(tmp_path).his_path)
    target = source.with_suffix(".h5")
    target.write_bytes(b"existing")
    source.write_bytes(source.read_bytes()[:-65])
    with pytest.raises(ValueError, match="Could not read full HIS map 3/3"):
        TreatmentDataService().convert_file_to_h5(source, target)
    assert target.read_bytes() == b"existing"
    assert set(tmp_path.iterdir()) == {source, target}
