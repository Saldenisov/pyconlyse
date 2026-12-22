"""Publication must preserve sibling permissions and reject a late competing writer."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from threading import Barrier

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))

import vd2_publication
from vd2_paired_export import write_paired_metadata


def test_two_writers_can_publish_exactly_one_complete_file(tmp_path):
    destination = tmp_path / "capture.h5"
    ready = Barrier(2)

    def publish(payload):
        try:
            with vd2_publication.new_artifact(destination) as staged:
                assert staged.parent == destination.parent
                staged.write_bytes(payload)
                ready.wait(timeout=5)
        except FileExistsError:
            return None
        return payload

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(publish, [b"first", b"second"]))
    assert results.count(None) == 1
    assert destination.read_bytes() == next(result for result in results if result)
    assert list(tmp_path.iterdir()) == [destination]


def test_flush_failure_leaves_no_publication_or_partial_sibling(tmp_path, monkeypatch):
    def fail(_):
        raise OSError("flush failure")

    monkeypatch.setattr(vd2_publication.os, "fsync", fail)
    with pytest.raises(OSError, match="flush failure"):
        with vd2_publication.new_artifact(tmp_path / "run.json") as staged:
            staged.write_text("test")
    assert not list(tmp_path.iterdir())


def test_sidecar_preserves_unrelated_staging_file_and_prior_result(tmp_path):
    source = tmp_path / "sample.h5"
    staged = source.with_suffix(".tmp")
    staged.write_text("other writer")
    summary = dict(first_map_with_electrons=False, job_id="test", status="failed", stop_reason="fault",
                   completed_at="instant", sample_name="sample", frames_recorded=3, pairs_recorded=1,
                   mode="fixed", bruit_artifact_id="dark")
    sidecar = Path(write_paired_metadata(source, summary, {})["metadata_path"])
    contents = sidecar.read_bytes()
    assert json.loads(contents)["frame_order"] == ["base", "absorption"]
    with pytest.raises(FileExistsError):
        write_paired_metadata(source, {**summary, "job_id": "retry"}, {})
    assert sidecar.read_bytes() == contents
    assert staged.read_text() == "other writer"
