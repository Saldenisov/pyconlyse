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
def test_late_publication_verifies_winner_and_keeps_source(tmp_path, monkeypatch, valid):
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
