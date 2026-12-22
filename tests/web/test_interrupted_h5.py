"""Force a real writer process to exit after HDF5 flush, without close or finalization."""

import os
from pathlib import Path
import subprocess
import sys

import h5py
import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web/backend")]

from pump_probe_v0_storage import V0TangoRunWriter
from vd2_paired_recovery import recover_paired
from vd2_project_manifest import fingerprint


EXIT_AFTER_FLUSH = 73


def _write_until_exit(folder, kind, boundary):
    # This hook runs only in the short-lived subprocess, on synthetic data.
    flush = h5py.File.flush

    def stop_after_flush(handle):
        flush(handle)
        if kind == "v0":
            if "transport/accepted" not in handle or len(handle["transport/accepted"]) != 2:
                return
            if int(handle["frame_counts"][0]) == boundary:
                os._exit(EXIT_AFTER_FLUSH)
        elif "raw_data" in handle and "metadata/committed_pairs" in handle:
            if len(handle["raw_data"]) != boundary:
                return
            if boundary == 2 and int(handle["metadata/committed_pairs"][()]) == 0:
                return
            os._exit(EXIT_AFTER_FLUSH)

    h5py.File.flush = stop_after_flush
    if kind == "vd2":
        from test_vd2_paired_recovery import capture
        capture(folder, tail=2)
    else:
        from test_trancon_tango_storage import config, frames, plan, record
        intent = plan()
        settings = {"delay_points_ps": [0., 2., 0.], "pulses_per_point": 2, "real_zero_ps": 0.,
                    "calibration_version": "fixture-v1"}
        data = dict(config(), mode="tango", settings=settings, sample_name="test", hardware_config={},
                    tango_run_plan={"profile": {"expected_config_fingerprint": "fixture-config-hash"},
                                    "dg645": {"source_sha256": "fixture"}})
        writer = V0TangoRunWriter([500., 600.], intent.delays, intent.positions, 2, data,
                                  run_id="interrupt", plan=intent, h5_directory=folder)
        record(writer, frames(), b"first")
        record(writer, frames(9.), b"next")
    raise AssertionError("Expected flush boundary was never reached")


def _crash(tmp_path, kind, boundary):
    child = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), str(tmp_path), kind, str(boundary)],
        cwd=tmp_path, env={**os.environ, "TEMP": str(tmp_path), "TMP": str(tmp_path), "TMPDIR": str(tmp_path)},
        capture_output=True, timeout=30,
    )
    assert child.returncode == EXIT_AFTER_FLUSH, child.stderr


@pytest.mark.parametrize("boundary", [1, 2])
def test_tango_inspect_and_resume_agree_across_count_flush(tmp_path, boundary):
    _crash(tmp_path, "v0", boundary)
    source = tmp_path / "interrupt.h5.partial"
    original = fingerprint(source)
    saved = V0TangoRunWriter.inspect_checkpoint(source, mm_per_ps=.5, stage_min_mm=-2., stage_max_mm=2.)
    assert saved["status"] == "interrupted" and saved["frame_counts"] == [boundary, 0, 0]
    assert (saved["next_point_index"], saved["next_shot_index"]) == divmod(boundary, 2)
    with h5py.File(source, "r") as handle:
        import json
        config = json.loads(handle["metadata/config_json"][()])
    child = V0TangoRunWriter.resume_from(source, config, expected_plan=saved["plan"], h5_directory=tmp_path)
    try:
        assert child.artifacts()["frame_counts"] == saved["frame_counts"]
        assert len(child._h5["transport/accepted"]) == boundary
        np.testing.assert_allclose(child._h5["od"][:, 0], 0. if boundary == 1 else np.log10(9.) / 2)
    finally:
        child.close()
    assert fingerprint(source) == original


@pytest.mark.parametrize("boundary", [1, 2, 3, 4])
def test_vd2_only_replays_matched_pairs_after_process_exit(tmp_path, boundary):
    _crash(tmp_path, "vd2", boundary)
    source = tmp_path / "water/signal.h5"
    original = fingerprint(source)
    output = source.with_name("recovered.h5")
    if boundary == 1:
        with pytest.raises(ValueError, match="No complete"):
            recover_paired(source, output)
        assert not output.exists()
    else:
        report = recover_paired(source, output)
        assert report["pairs_recorded"] == 1 and report["discarded_frames"] == boundary - 2
        with h5py.File(output, "r") as h:
            assert len(h["raw_data"]) == len(h["oscilloscope/C1/adc"]) == len(h["oscilloscope/C2/adc"]) == 2
    assert fingerprint(source) == original


if __name__ == "__main__":
    _write_until_exit(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
