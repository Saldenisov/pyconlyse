"""Interrupt camera and scope recording at real HDF5 flush boundaries."""

import base64
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import h5py
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))

from vd2_paired_recovery import recover_paired
from vd2_paired_storage import DarkReference, PairedRecording
from vd2_project_manifest import fingerprint
from vd2_waveforms import store_waveforms


def capture(root, *, tail=0, unmatched=False, first=True, scope=True, auto=False):
    folder = root / "water"
    folder.mkdir()
    path = folder / "signal.h5"
    dark_path = folder / "bruit.h5"
    shape = (4, 5)
    with h5py.File(dark_path, "x") as handle:
        handle["raw_data"] = np.full((2, *shape), 10, dtype=np.uint16)
    dark = DarkReference("dark-1", {"h5": {"path": "water/bruit.h5", **fingerprint(dark_path)}},
                         np.full(shape, 10.), (), np.arange(4.) + 500., np.arange(5.), "us", "")
    config = {"first_map_with_electrons": first, "photodiode_mode": "record" if scope else "off",
              "sample_description": "water", "sample_voice": {"mime": "audio/ogg", "transcript": "water",
              "data": base64.b64encode(b"OggS note").decode()}}
    if auto:
        config["photodiode_mode"] = "auto"
    run = PairedRecording(path, dark, config, {"streak_control": {"values": {"gain": 12}}})
    with run.file as h:
        run.metadata.attrs["spectral_reference"] = json.dumps({"start": 0, "stop": 3})
        run.metadata["time_calibration_json"] = '{"scale": 1}'
        if scope:
            group = h.create_group("oscilloscope")
            group["profile_json"] = '{"id": "test"}'
            group["warmup/camera_sequence"] = [98, 99]
        for i in range(2 + tail):
            role = first == (i % 2 == 0)
            image = np.full(shape, 90 if role else 110, dtype=np.uint16)
            run.append(image, 100 + i, 1000. + i * 100., int(role))
            if scope and not (unmatched and i == 1 + tail):
                trace = SimpleNamespace(adc=np.arange(12, dtype=np.int8), dt=1e-9, t0=0.,
                                        gain=.01, offset=0., ceiling=119.)
                t = 1. + i * .1
                store_waveforms(group, 100 + i, (t, t - .01, t + .01, trace, trace))
            if i == 1:
                run.commit_pair()
    return path


@pytest.mark.parametrize("scope", [True, False])
def test_auto_can_recover_camera_pairs_with_one_or_no_traces(tmp_path, scope):
    path = capture(tmp_path, auto=True, scope=scope, unmatched=True)
    output = path.with_name("copy.h5")
    report = recover_paired(path, output)
    assert report["waveform_frames"] == int(scope) and report["frames_recorded"] == 2
    with h5py.File(output) as h:
        assert ("oscilloscope" in h) == scope
        if scope:
            np.testing.assert_array_equal(h["oscilloscope/camera_sequence"], [100])
            assert len(h["oscilloscope/C2/adc"]) == 1


@pytest.mark.parametrize("tail,unmatched", [(0, False), (1, True), (1, False), (2, True), (2, False)])
@pytest.mark.parametrize("first", [True, False])
def test_interrupted_pair_preserves_phase_and_scope_without_mutating_source(tmp_path, tail, unmatched, first):
    path = capture(tmp_path, tail=tail, unmatched=unmatched, first=first)
    output = path.with_name("copy.h5")
    original = fingerprint(path)
    report = recover_paired(path)
    assert report["discarded_frames"] == tail and not output.exists()
    assert recover_paired(path, output) == report
    with h5py.File(output, "r") as h:
        np.testing.assert_allclose(h["paired_od"], np.log10(100 / 80))
        np.testing.assert_array_equal(h["valid_pair_count"], np.ones((4, 5)))
        assert h["raw_data"].shape == (2, 4, 5)
        assert h["bruit/raw_data"].shape == (2, 4, 5)
        assert h["metadata"].attrs["status"] == "stopped"
        assert h["metadata"].attrs["pair_count"] == 1
        assert h["metadata"].attrs["frame_count"] == 2
        assert h["metadata/voice_note"][:].tobytes() == b"OggS note"
        assert h["metadata/voice_note"].attrs["transcript"] == "water"
        assert json.loads(h["metadata"].attrs["streak_camera_settings"])["gain"] == 12
        assert json.loads(h["metadata"].attrs["spectral_reference"])["stop"] == 3
        assert json.loads(h["metadata/time_calibration_json"][()])["scale"] == 1
        assert h["oscilloscope/C2/adc"].shape == (2, 12)
        assert h["oscilloscope/warmup/camera_sequence"][0] == 98
        assert json.loads(h["oscilloscope/profile_json"][()])["id"] == "test"
        np.testing.assert_array_equal(h["oscilloscope/camera_sequence"], [100, 101])
    with pytest.raises(FileExistsError):
        recover_paired(path, output)
    with pytest.raises(FileExistsError):
        recover_paired(path, path)
    assert fingerprint(path) == original


@pytest.mark.parametrize("damage", ["raw", "phase", "gap", "time", "axis", "bruit", "voice", "background",
                                    "scope", "short_trace", "reference", "lost_voice", "settings", "completed", "empty", "unmatched"])
def test_damage_to_confirmed_pair_never_publishes_output(tmp_path, damage):
    path = capture(tmp_path, unmatched=damage == "unmatched")
    output = path.with_name("copy.h5")
    with h5py.File(path, "r+") as h:
        if damage == "raw":
            h["raw_data"][1, 0, 0] += 1
        elif damage == "phase":
            h["beam_on"][1] = 1
        elif damage == "gap":
            h["camera_sequence"][1] += 1
        elif damage == "time":
            h["camera_timestamp_ms"][1] += 20
        elif damage == "axis":
            h["wavelengths"][1] = np.nan
        elif damage == "bruit":
            with h5py.File(path.with_name("bruit.h5"), "r+") as dark:
                dark["raw_data"][0, 0, 0] += 1
        elif damage == "voice":
            h["metadata/voice_note"][0] = 0
        elif damage == "lost_voice":
            del h["metadata/voice_note"]
        elif damage == "settings":
            h["metadata"].attrs["machine_before"] = "{}"
        elif damage == "background":
            h["background"][0, 0] += 1
        elif damage == "scope":
            h["oscilloscope/camera_sequence"][0] += 1
        elif damage == "short_trace":
            h["oscilloscope/C1/adc"].resize(1, axis=0)
        elif damage == "reference":
            h["metadata"].attrs["spectral_reference"] = '{"start": 1, "stop": 200}'
        elif damage == "completed":
            h["metadata"].attrs["status"] = "completed"
        elif damage == "empty":
            h["metadata/committed_pairs"][()] = 0
    original = fingerprint(path)
    with pytest.raises(ValueError):
        recover_paired(path, output)
    assert not output.exists() and fingerprint(path) == original


def test_pre_checkpoint_recording_requires_explicit_legacy_mode(tmp_path):
    path = capture(tmp_path, scope=False, tail=1)
    with h5py.File(path, "r+") as h:
        del h["metadata/committed_pairs"]
        del h["raw_sha256"]
    with pytest.raises(ValueError, match="legacy"):
        recover_paired(path)
    report = recover_paired(path, path.with_name("copy.h5"), legacy=True)
    assert report["legacy"] and report["pairs_recorded"] == 1
    assert report["discarded_frames"] == 1 and not report["waveforms"]


@pytest.mark.parametrize("damage_last", [False, True])
def test_each_confirmed_raw_pair_is_read_once_and_only_published_after_validation(tmp_path, monkeypatch, damage_last):
    path = capture(tmp_path, tail=2, scope=False)
    output = path.with_name("copy.h5")
    with h5py.File(path, "r+") as h:
        h["metadata/committed_pairs"][()] = 2
        h["raw_data"].attrs["test_setting"] = "preserved"
        if damage_last:
            h["raw_data"][3, 0, 0] += 1
        expected = h["raw_data"][...]
    read = h5py.Dataset.__getitem__
    ranges = []

    def observe(data, key, *args, **kwargs):
        if data.name == "/raw_data" and Path(data.file.filename) == path:
            ranges.append(key)
        return read(data, key, *args, **kwargs)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", observe)
    if damage_last:
        with pytest.raises(ValueError, match="digest mismatch at frame 3"):
            recover_paired(path, output)
        assert not output.exists()
        assert not list(path.parent.glob(".vd2-publish-*.tmp"))
    else:
        recover_paired(path, output)
        with h5py.File(output, "r") as saved:
            np.testing.assert_array_equal(saved["raw_data"][...], expected)
            assert saved["raw_data"].attrs["test_setting"] == "preserved"
            np.testing.assert_allclose(saved["paired_od"], np.log10(100 / 80))
    assert ranges == [slice(0, 2), slice(2, 4)]
