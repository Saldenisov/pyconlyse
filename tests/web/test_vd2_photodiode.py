"""Replay paired camera and scope data without opening a device."""
import json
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
