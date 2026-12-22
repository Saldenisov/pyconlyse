"""Validate terminal VD2 photodiode reports against synchronized H5 rows."""

from pathlib import Path
import sys
from types import SimpleNamespace

import h5py
import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web/backend")]

from vd2_paired_recovery import _check_sync
from vd2_waveform_evidence import check_waveform_summary
from vd2_waveforms import store_waveforms


LENGTH_CHANGE = "WaveSurfer trace length changed during recording"


def _verify(tmp_path, mode, stored, count, report, *, frames=2):
    config = {"first_map_with_electrons": True, "photodiode_mode": mode}
    path = tmp_path / "capture.h5"
    with h5py.File(path, "x") as h5:
        meta = h5.create_group("metadata")
        h5["camera_sequence"] = np.arange(100, 100 + frames, dtype="i8")
        h5["camera_timestamp_ms"] = 1000. + 100. * np.arange(frames)
        h5["beam_on"] = np.arange(frames) % 2 == 0
        if stored is not None or count:
            group = h5.create_group("oscilloscope")
            meta.attrs["photodiode_mode"] = mode
            if stored is not None:
                group.attrs["status"] = stored
            if mode == "correct":
                group["profile_json"] = "{}"
            trace = SimpleNamespace(adc=np.arange(12, dtype=np.int8), dt=1e-9, t0=0.,
                                    gain=.01, offset=0., ceiling=119.)
            for i in range(frames - count, frames):
                t = 1. + i * .1
                store_waveforms(group, 100 + i, (t, t - .01, t + .01, trace, trace))

    with h5py.File(path, "r") as h5:
        traces = _check_sync(h5, frames, config, allow_unpaired_tail=frames % 2 == 1)
        assert traces == count
        summary = {} if report is None else {"photodiode": report}
        check_waveform_summary(h5, config, summary, traces, frames)


@pytest.mark.parametrize("mode, stored, count, status, detail", [
    ("off", None, 0, None, ""),
    ("record", None, 2, None, ""),
    ("correct", None, 2, None, ""),
    ("record", "complete", 2, "complete", ""),
    ("auto", None, 0, "not applicable", "Flash lamp only"),
    ("auto", None, 0, "unavailable", "Scope unavailable"),
    ("auto", "complete", 2, "complete", ""),
    ("auto", "unavailable", 0, "unavailable", "No traces"),
    ("auto", "partial", 1, "partial", "Missing synchronized C1/C2 traces"),
    ("auto", "unverified", 2, "unverified", "Settings changed"),
    ("auto", "unverified", 1, "partial", LENGTH_CHANGE),
    ("auto", "unverified", 0, "unavailable", LENGTH_CHANGE),
])
def test_valid_terminal_waveform_report(tmp_path, mode, stored, count, status, detail):
    report = None if status is None else {"status": status, "frames": count, "detail": detail}
    _verify(tmp_path, mode, stored, count, report)


def test_stopped_tail_counts_the_last_trace(tmp_path):
    _verify(tmp_path, "auto", "complete", 3, {"status": "complete", "frames": 3, "detail": ""}, frames=3)


@pytest.mark.parametrize("mode, stored, count, status", [
    ("off", None, 0, "unavailable"),
    ("off", "complete", 2, None),
    ("record", "unverified", 2, None),
    ("correct", "complete", 2, "partial"),
    ("auto", "complete", 2, None),
    ("auto", None, 2, "complete"),
    ("auto", None, 0, "complete"),
    ("auto", "complete", 1, "complete"),
    ("auto", "partial", 1, "complete"),
    ("auto", "partial", 2, "partial"),
    ("auto", "unverified", 2, "complete"),
    ("auto", "unverified", 1, "partial"),
    ("auto", "recording", 1, "recording"),
    ("auto", "unavailable", 0, "not applicable"),
])
def test_inconsistent_terminal_waveform_report(tmp_path, mode, stored, count, status):
    report = None if status is None else {"status": status, "frames": count, "detail": ""}
    with pytest.raises(ValueError, match="WaveSurfer|photodiode"):
        _verify(tmp_path, mode, stored, count, report)


@pytest.mark.parametrize("report", [
    "partial", {}, {"status": "partial", "frames": 1},
    {"status": "partial", "frames": 1, "detail": None},
    {"status": "partial", "frames": True, "detail": ""},
    {"status": "partial", "frames": 1.0, "detail": ""},
    {"status": "partial", "frames": 2, "detail": ""},
])
def test_report_requires_the_verified_integer_trace_count(tmp_path, report):
    with pytest.raises(ValueError, match="photodiode report"):
        _verify(tmp_path, "auto", "partial", 1, report)
