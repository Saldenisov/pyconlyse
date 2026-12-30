"""Replay paired camera and scope data without opening a device."""
import json
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from queue import Queue

import h5py
import numpy as np
import pytest

from DeviceServers.instruments.lecroy.wavesurfer import Trace
from utilities.dataio.vd2_photodiode import PROFILES, corrected_od, intensities
from web.backend.vd2_waveforms import Waveforms


def sample(stamp, level):
    c1 = np.zeros(10002, dtype=np.int8)
    c1[740:] = 50
    c2 = np.full_like(c1, level)
    def trace(data):
        return Trace(-1.48e-6, 2e-9, data * .04, (stamp,), data, .04, 0., 119.)
    return stamp, stamp - .01, stamp + .01, trace(c1), trace(c2)


@pytest.fixture
def capture(tmp_path):
    with h5py.File(tmp_path / "pair.h5", "w") as h:
        ws = object.__new__(Waveforms)
        ws.update = None
        ws.frames = ws.expected = 0
        ws.queue = Queue()
        ws.error = None
        g = ws.group = h.create_group("oscilloscope")
        g.attrs["settings"] = json.dumps(dict(
            id="LECROY,WS10,LCRY0350N10087,8", trigger="EDGE,SR,C1,HT,OFF",
            trigger_slope="POS", trigger_level_v=1.3,
            channels={"C2": dict(volts_div=.255, offset_v=0., coupling="D1M", attenuation=1)}))
        profile = json.loads(PROFILES.read_text())[0]
        config = dict(time_range="1 us", camera={"mcp_gain": 0}, delays={"a": .0021887, "e": .0022066},
                      optics=dict(grating=2, wavelength_nm=650., exit_mirror="Front", side_entry_iris=50))
        h.create_group("metadata").attrs["machine_before"] = json.dumps(dict(
            direct_tango=config, time_calibration={"id": profile["time_calibration"]},
            spectral_calibration={"id": profile["spectral_calibration"]}))
        h["timedelays"] = np.linspace(0, 1.053001, 508)
        wave = np.arange(640, dtype=float)
        wave[240:288] = np.repeat(profile["centers_nm"], 16)
        h["wavelengths"] = wave
        h["raw_data"] = np.full((2, 640, 508), 300, dtype="u2")
        h["background"] = np.full((640, 508), 100.)
        h["camera_sequence"] = [20, 21]
        h["camera_timestamp_ms"] = [1000, 1100]
        h["beam_on"] = [1, 0]
        for i in range(2):
            ws.queue.put(sample(1 + .1*i, 20))
            ws.match(20+i, 1000+i*100, False)
        yield h, ws


def calculate(h, selected=(0, 1)):
    return corrected_od(h, selected, h["raw_data"].__getitem__)[0]


def test_recalculate_uses_raw_diode_and_role_order(capture):
    h, ws = capture
    np.testing.assert_array_equal(calculate(h), np.zeros((3, 508)))
    h["oscilloscope/C2/adc"][0] = 18
    result = calculate(h)
    assert np.ptp(result[:, -1]) > 0
    h["beam_on"][:] = [0, 1]
    np.testing.assert_allclose(calculate(h), -result, atol=1e-14)
    with pytest.raises(ValueError, match="complete active"):
        calculate(h, [1])


def test_scope_does_not_shift_missing_pulse(capture):
    h, ws = capture
    ws.queue.put(sample(1.3, 10))
    with pytest.raises(ValueError, match="frame 22"):
        ws.match(22, 1200, False)
    assert len(ws.group["camera_sequence"]) == 2
    ws.group["timestamp_s"][1] = 1.
    with pytest.raises(ValueError, match="synchronized"):
        intensities(h)


@pytest.mark.parametrize("drop", ["none", "first", "disconnect", "buffered", "settings", "prime"])
def test_auto_records_only_matched_frames_and_reports_degradation(tmp_path, monkeypatch, drop):
    from web.backend import vd2_waveforms as ws
    settings = dict(trigger="EDGE,SR,C1,HT,OFF", mode="NORM", trigger_slope="POS", trigger_level_v=1.3,
                    format="DEF9,BYTE,BIN", transfer="SP,0,NP,0,FP,0,SN,0", time_div_s=2e-6,
                    trigger_delay_s=-8.52e-6, channels={"C1":dict(enabled=True),
                                                       "C2":dict(enabled=True, volts_div=.255, offset_v=0)})
    fake = SimpleNamespace(settings=lambda: dict(settings))
    monkeypatch.setattr(ws, "connect", lambda *a, **k: nullcontext(fake))
    def before(_):
        if drop == "prime":
            raise TimeoutError("no response")
        return None
    monkeypatch.setattr(ws.Waveforms, "_read_c2", before)
    monkeypatch.setattr(ws.Waveforms, "_collect", lambda _: None)
    result = {}
    with h5py.File(tmp_path / "trace.h5", "w") as h, ExitStack() as stack:
        reader = ws.capture_scope(stack, {}, "auto", result.update, flash=True)
        reader.start(SimpleNamespace(file=h, metadata=h.create_group("metadata")), "auto")
        if drop != "first":
            reader.queue.put(sample(1., 20))
        if drop != "disconnect":
            reader.queue.put(sample(1.1, 21))
        reader.match(20, 1000., False)
        if drop in ("disconnect", "buffered"):
            reader.error = ConnectionError("disconnected")
        reader.match(21, 1100., False)
        if drop == "settings":
            settings["mode"] = "STOP"
        reader.verify()
        if drop == "prime":
            assert "oscilloscope" not in h and result["photodiode"]["status"] == "unavailable"
            return
        expected = {"first":[21], "disconnect":[20]}.get(drop, [20, 21])
        assert h["oscilloscope/camera_sequence"][:].tolist() == expected
        assert result["photodiode"]["frames"] == len(expected)
        status = {"none":"complete", "settings":"unverified", "buffered":"unverified"}.get(drop, "partial")
        assert result["photodiode"]["status"] == h["oscilloscope"].attrs["status"] == status
        if status != "complete":
            with pytest.raises(ValueError, match="Incomplete or unverified"):
                intensities(h)


def test_required_scope_failures_raise_and_off_never_connects(monkeypatch):
    from web.backend import vd2_waveforms as ws
    def offline(*args, **kwargs):
        raise TimeoutError("offline")
    monkeypatch.setattr(ws, "connect", offline)
    with ExitStack() as stack:
        assert ws.capture_scope(stack, {}, "off", dict().update, flash=True) is None
        for mode in ("record", "correct"):
            with pytest.raises(TimeoutError, match="offline"):
                ws.capture_scope(stack, {}, mode, dict().update, flash=True)


def test_wrong_grating_or_saturated_trace(capture):
    h, ws = capture
    meta = h["metadata"].attrs
    machine = json.loads(meta["machine_before"])
    machine["direct_tango"]["optics"]["grating"] = 1
    meta["machine_before"] = json.dumps(machine)
    with pytest.raises(ValueError, match="No matching"):
        calculate(h)
    ws.group["C2/adc"][0, 10] = 119
    with pytest.raises(ValueError, match="Clipped"):
        intensities(h)

def test_decay_matters_at_fixed_amplitude(capture):
    h, ws = capture
    q = intensities(h)
    ws.group["C2/adc"][0, 3000:3700] = 18
    np.testing.assert_array_equal(intensities(h), q)
    changed = calculate(h)
    assert np.abs(changed[:, 30:]).max() > 1e-6
    ws.group["C2/adc"][0, 4000:] = 0
    with pytest.raises(ValueError, match="C2 decay"):
        calculate(h)


def test_reference_precedence_and_no_diode_baseline(capture):
    h, ws = capture
    h["raw_data"][0, :, 30:40] = 500
    np.testing.assert_allclose(calculate(h)[:, -1], 0.)
    h["metadata"].attrs["spectral_reference"] = json.dumps(
        dict(start=30, stop=40, column_start=240, column_stop=256))
    result = calculate(h)
    assert result.shape == (1, 508)
    np.testing.assert_allclose(result[0, -1], np.log10(2))
    np.testing.assert_allclose(result[0, 30:40], 0.)
    custom = dict(start=0, stop=10, column_start=256, column_stop=272)
    od, _, _ = corrected_od(h, [0, 1], h["raw_data"].__getitem__, custom)
    np.testing.assert_allclose(od[:, -1], 0.)
    del h["oscilloscope"]
    base, _, _ = corrected_od(h, [0, 1], h["raw_data"].__getitem__, use_diode=False)
    np.testing.assert_allclose(base, result)
    with pytest.raises(ValueError, match="no per-flash"):
        calculate(h)


def test_reanchor_and_check_operator_region(capture):
    h, ws = capture
    ws.group["C2/adc"][0, 3000:3700] = 18
    read = h["raw_data"].__getitem__
    od, *_ = corrected_od(h, [0, 1], read, dict(start=10, stop=25))
    np.testing.assert_allclose(od[:, 10:25].mean(1), 0, atol=1e-14)
    with pytest.raises(ValueError, match="overlap"):
        corrected_od(h, [0, 1], read, dict(start=0, stop=30, column_start=10, column_stop=20))
    with pytest.raises(ValueError, match="reference rows"):
        corrected_od(h, [0, 1], read, dict(start=10, stop=10))


def test_two_calibrations_reuse_each_detector_frame(capture):
    from utilities.dataio.vd2_photodiode import corrected_od_both

    h, ws = capture
    ws.group["C2/adc"][0, 3000:3700] = 18
    h["raw_data"][1, 242:250, 40:70] = 405
    h["beam_on"][:] = [0, 1]
    ref = dict(start=10, stop=20, column_start=231, column_stop=275)
    calls = []

    def read(index):
        calls.append(index)
        return h["raw_data"][index]

    output = corrected_od_both(h, [0, 1], read, ref)
    assert calls == [1, 0]
    assert [len(centers) for _, centers, _ in output] == [4, 3]
    for use_diode, (result, centers, count) in zip((False, True), output):
        expected, waves, pairs = corrected_od(h, [0, 1], read, ref, use_diode=use_diode)
        assert count == pairs == 1
        np.testing.assert_array_equal(result, expected)
        np.testing.assert_array_equal(centers, waves)


@pytest.mark.parametrize("damaged", [False, True])
def test_auto_export_of_both_corrections_with_independent_failures(
    capture, tmp_path, monkeypatch, damaged,
):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web/backend"))
    import vd2_auto_treatment as auto

    h, ws = capture
    h["metadata"].attrs["spectral_reference"] = json.dumps(
        dict(start=3, stop=18, column_start=245, column_stop=284)
    )
    ws.group["C2/adc"][0, 3000:3700] = 18
    if damaged:
        ws.group["C2/adc"][1, 10] = 119
    h.flush()
    outcome = {}
    provenance = []
    project = dict(project_folder=tmp_path, manifest_path="unused", project_id="project")
    sample = dict(name="air", inputs={"ABS+BASE": h.filename}, artifact_ids={},
                  paired=True, photodiode_mode="correct", result_paths={})
    monkeypatch.setattr(auto, "record_project_treatment", lambda meta, *_: provenance.append(meta))
    reads = []
    raw_read = h5py.Dataset.__getitem__

    def observe(dataset, index):
        if dataset.name == "/raw_data":
            reads.append(int(index))
        return raw_read(dataset, index)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", observe)
    auto._process_default_results(project, sample, outcome.update)
    assert outcome["treatment_status"] == ("partial" if damaged else "completed"), outcome
    paths = outcome["dat_paths"]
    assert {"averaged", "matched_spectral_sum", "paired_spectral"} <= paths.keys()
    assert {meta["calc_mode"] for meta in provenance} == paths.keys()
    assert provenance[-1]["spectral_reference"]["start"] == 3
    assert sorted(reads) == [0, 1]
    if damaged:
        assert "Clipped" in outcome["treatment_warning"]
        assert "photodiode_2d" not in paths
    else:
        assert len(paths) == 4
        expected = calculate(h)
        actual = np.loadtxt(paths["photodiode_2d"])[1:, 1:]
        np.testing.assert_allclose(actual, expected, rtol=5e-12, atol=1e-18)


def test_four_od_exports_share_masked_phase_reads_across_many_windows(capture, monkeypatch):
    from pathlib import Path

    from utilities.dataio import vd2_photodiode as pd
    from utilities.dataio import vd2_spectral_od as od
    from utilities.dataio.vd2_adjacent_od import AdjacentOD
    from utilities.dataio.vd2_default_od import standard_exports

    h, _ = capture
    count = 114
    del h["beam_on"], h["raw_data"]
    h["raw_data"] = h.create_dataset("frames", (count, 640, 508), dtype="u2")
    roles = np.tile([0, 1, 1, 0], count // 4 + 1)[:count]
    h["beam_on"] = roles
    selected = np.ones(count, dtype=bool)
    selected[[0, 12, 39, 43, 82, 83, 112]] = False
    h["map_selection/included"] = selected
    h["metadata"].attrs["spectral_reference"] = json.dumps(
        dict(start=2, stop=21, column_start=230, column_stop=275)
    )
    h.flush()
    # Synthetic pixels avoid creating a large fixture. The two-frame case
    # above separately exercises the real per-flash WaveSurfer validation.
    rng = np.random.default_rng(42)
    features = rng.uniform(.98, 1.02, (count, len(pd.DECAY_US)))
    monkeypatch.setattr(pd, "pulse_features", lambda _: features)
    levels = rng.integers(210, 390, size=count)
    reads = []

    def read(index):
        reads.append(index)
        frame = np.full((640, 508), levels[index], dtype="u2")
        frame[240:267, 31:50] += int(index)
        return frame

    ids = np.flatnonzero(selected)
    original = od.h5_maps

    def track(*args):
        return original(*args)[0], read

    monkeypatch.setattr(od, "h5_maps", track)
    paths = {"ABS+BASE": Path(h.filename)}
    standard = standard_exports(paths, True)
    expected_reads = list(reads)
    reads.clear()
    high_water = []
    add = AdjacentOD.add_base

    def observe(self, index, frame):
        add(self, index, frame)
        high_water.append(len(self._pending))

    monkeypatch.setattr(AdjacentOD, "add_base", observe)
    combined = standard_exports(paths, True, with_binned=True)
    assert reads == expected_reads
    assert 1 < max(high_water) <= od.MATCH_WINDOW + 1
    assert len(combined) == 4
    for mode, (data, _, _) in standard.items():
        assert data.tobytes() == combined[mode][0].tobytes()
    for mode in (pd.BASIC, pd.MODE):
        actual, axes, region = combined[mode]
        reference, waves, pairs = corrected_od(h, ids, read, use_diode=mode == pd.MODE)
        assert reference.tobytes() == actual.tobytes()
        np.testing.assert_array_equal(waves, axes.wavelengths)
        assert axes.number_maps == 2 * pairs
        assert region["start"] == 2


def test_large_projection_can_use_the_separate_binned_pass(capture, monkeypatch):
    from pathlib import Path

    from utilities.dataio import vd2_adjacent_od
    from utilities.dataio.vd2_default_od import binned_exports, standard_exports

    h, _ = capture
    h.flush()
    path = Path(h.filename)
    monkeypatch.setattr(vd2_adjacent_od, "_MAX_PENDING_BYTES", 1)
    results = standard_exports({"ABS+BASE": path}, True, with_binned=True)
    assert set(results) == {"averaged", "matched_spectral_sum"}
    assert set(binned_exports(path)) == {"paired_spectral", "photodiode_2d"}
