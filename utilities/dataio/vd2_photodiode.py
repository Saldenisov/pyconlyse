"""VD2 air-calibrated wavelength/time response to the relative C2 signal."""
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import uniform_filter1d

from .vd2_spectral_od import recorded_paired_reference, reference_columns

MODE = "photodiode_2d"
BASIC = "paired_spectral"
MODEL = "ws10-decay-v2"
DECAY_US = (2.4, 3., 4., 6., 8., 12., 15., 18.)
PROFILES = Path(__file__).with_name("vd2_diode_profiles.json")
BASELINE_V = 0.012720574904814234  # C2 at -15 to -9 us relative to E, 183 flashes
WIDTH = 16
REFERENCE = 30
_TRACE_BLOCK_BYTES = 256 * 1024
_TIME_US = np.arange(-1.4, 18.4, .005)
_BINS = np.arange(-.95, 14, .1)
_AMPLITUDE_US = _BINS[(_BINS >= 1.2) & (_BINS < 2.4)]


def profile_for(machine, settings, saved=None):
    config = machine.get("direct_tango", {})
    optics = config.get("optics", {})
    timing = config.get("delays", {})
    c2 = settings.get("channels", {}).get("C2", {})
    if (config.get("time_range") == "1 us" and config.get("camera", {}).get("mcp_gain") == 0
            and timing.get("a") == .0021887 and timing.get("e") == .0022066
            and optics.get("exit_mirror") == "Front" and optics.get("side_entry_iris") == 50
            and c2.get("volts_div") == .255 and c2.get("offset_v") == 0
            and c2.get("coupling") == "D1M" and c2.get("attenuation") == 1
            and settings.get("trigger") == "EDGE,SR,C1,HT,OFF"
            and settings.get("trigger_level_v") == 1.3 and settings.get("trigger_slope") == "POS"
            and settings.get("id", "").split(",")[2:3] == ["LCRY0350N10087"]):
        # Legacy H5 files freeze an amplitude-only fit. Reprocess their raw C2
        # with the matching v2 calibration, without modifying the source file.
        if saved and saved.get("model") not in (None, MODEL):
            raise ValueError("Unsupported embedded WaveSurfer calibration")
        profiles = ([saved] if saved and saved.get("model") == MODEL
                    else json.loads(PROFILES.read_text(encoding="utf-8")))
        for profile in profiles:
            if (optics.get("grating") == profile["grating"]
                    and abs(optics["wavelength_nm"] - profile["center_nm"]) < .01
                    and machine["time_calibration"]["id"] == profile["time_calibration"]
                    and machine["spectral_calibration"]["id"] == profile["spectral_calibration"]):
                return profile
    raise ValueError("No matching VD2 photodiode calibration. Use Record only for this setup.")


def basis(t):
    t = np.asarray(t, dtype=np.float32)
    if t.shape != (508,) or not np.all(np.diff(t) > 0) or not np.isclose(t[-1], 1.053001, atol=.0001):
        raise ValueError("Unexpected streak time axis for the photodiode profile")
    u = t / t[-1]
    h = np.column_stack([u, u**2, u**3])
    return h - h[:REFERENCE].mean(0)


def pulse(c1, c2, baseline):
    """Return amplitude and seven relative C2 decay levels, aligned on C1."""
    a, t0, dt, gain, offset, _ = c1
    b, start, step, scale, zero, ceiling = c2
    crossings = np.flatnonzero(a * gain - offset > 1.3)
    if not len(crossings) or abs(edge := (t0 + crossings[0] * dt) * 1e6) > .2:
        raise ValueError("Missing or displaced C1 rising edge")
    del crossings
    dx = step * 1e6
    origin = start * 1e6 - edge
    if (not .00199 < dx < .00201 or abs(origin + 1.48) > .15 or len(b) < 9900
            or b.max() >= ceiling or b.min() <= -ceiling):
        raise ValueError("Clipped C2 or incompatible WaveSurfer timebase")
    raw = b.astype(float)
    raw *= scale
    raw -= zero
    raw -= baseline
    volts = uniform_filter1d(raw, max(1, round(.005 / dx)))
    y = np.interp((_TIME_US - origin) / dx, np.arange(len(b), dtype=float), volts)
    del volts
    q = np.interp(_AMPLITUDE_US, _TIME_US, uniform_filter1d(y, 20)).mean()
    if not np.isfinite(q) or q <= 0:
        raise ValueError("Nonpositive photodiode intensity")
    bounds = np.ceil((np.asarray(DECAY_US) - origin) / dx).astype(int)
    if bounds[-1] > len(raw):
        raise ValueError("Incomplete C2 decay")
    cumulative = np.empty(len(raw) + 1)
    cumulative[0] = 0
    raw.cumsum(out=cumulative[1:])
    levels = np.diff(cumulative[bounds]) / np.diff(bounds)
    if not np.all(np.isfinite(levels) & (levels > 0)):
        raise ValueError("Missing or nonpositive C2 decay")
    return np.r_[q, levels / q]


TRACE_FIELDS = ("t0_s", "dt_s", "gain_v", "offset_v", "adc_max")
TRACE_DATASETS = ("timestamp_s", "pc_request_time_s", "pc_response_time_s", "C2/baseline_v") + tuple(
    f"{channel}/{field}" for channel in ("C1", "C2") for field in ("adc", *TRACE_FIELDS)
)


def validate_waveform_timing(h, *, prefix=None, allow_unpaired_tail=False, sparse=False):
    """Treatment needs full pairs. A stopped-run metadata check can verify one extra trace."""
    if "oscilloscope" not in h:
        raise ValueError("This paired H5 has no per-flash WaveSurfer records")
    g = h["oscilloscope"]
    if prefix is None and g.attrs.get("status", "complete") != "complete":
        raise ValueError("Incomplete or unverified WaveSurfer capture")
    n = len(h["raw_data"]) if prefix is None else prefix
    seq = h["camera_sequence"][:n]
    t = h["camera_timestamp_ms"][:n] / 1000
    incomplete = n % 2 and not (allow_unpaired_tail and prefix is not None and n >= 3)
    if (not n or incomplete or len(t) != n or len(seq) != n or not np.all(np.diff(seq) > 0)
            or not np.all(np.diff(seq)[::2] == 1) or not np.all(np.abs(np.diff(t) - .1 * np.diff(seq)) < .003)):
        raise ValueError("WaveSurfer and camera frames are not synchronized")
    if sparse:
        # Only recovery may retain a subset of traces. OD always requires every frame.
        if prefix is None:
            raise ValueError("Sparse WaveSurfer rows require a committed camera prefix")
        observed = g["camera_sequence"][:] if "camera_sequence" in g else np.array([], dtype="i8")
        if observed.dtype.kind != "i" or not np.all(np.diff(observed) > 0):
            raise ValueError("Invalid WaveSurfer sequence")
        n = int(np.searchsorted(observed, seq[-1], side="right"))
        if not n:
            return 0
        indices = np.searchsorted(seq, observed[:n])
        seq, t = seq[indices], t[indices]
    required = TRACE_DATASETS + (("camera_sequence",) if prefix is not None else ())
    if any(key not in g or (len(g[key]) != n if prefix is None else len(g[key]) < n) for key in required):
        raise ValueError("Incomplete WaveSurfer capture")
    rows = slice(n)
    start, end = g["pc_request_time_s"][rows] - t, g["pc_response_time_s"][rows] - t
    if (len(np.unique(g["timestamp_s"][rows])) != n
            or not np.all((start >= -.04) & (start < .055) & (end >= start) & (end < .075) & (end > -.025))
            or ("camera_sequence" in g and ((prefix is None and len(g["camera_sequence"]) != n)
                                           or not np.array_equal(g["camera_sequence"][rows], seq)))):
        raise ValueError("WaveSurfer and camera frames are not synchronized")
    return n


def pulse_features(h):
    """Validate all timestamps before reading bounded blocks of adjacent traces."""
    n = validate_waveform_timing(h)
    g = h["oscilloscope"]
    channels = (g["C1"], g["C2"])
    fields = [[ch[name] for name in TRACE_FIELDS] for ch in channels]
    raw = [ch["adc"] for ch in channels]
    if any(ds.ndim != 2 or not ds.shape[1] for ds in raw):
        raise ValueError("Invalid WaveSurfer trace shape")
    row_bytes = sum(ds.shape[1] * ds.dtype.itemsize for ds in raw)
    block_size = min(256, max(1, _TRACE_BLOCK_BYTES // row_bytes))
    baseline = g["C2/baseline_v"]
    result = np.empty((n, len(DECAY_US)))
    for start in range(0, n, block_size):
        rows = slice(start, min(start + block_size, n))
        params = [np.column_stack([field[rows] for field in ch]) for ch in fields]
        a, b = (ds[rows] for ds in raw)
        for i, base in enumerate(baseline[rows]):
            result[start + i] = pulse(
                (a[i], *params[0][i]), (b[i], *params[1][i]), base
            )
        del a, b
    return result


def intensities(h):
    return pulse_features(h)[:, 0]


def reference_region(h, override=None):
    """Use operator rows and columns, falling back only when no selection exists."""
    height, width = len(h["timedelays"]), len(h["wavelengths"])
    if override is None:
        override = recorded_paired_reference(h["metadata"].attrs, height, width)
    if override is None:
        override = {"start": 0, "stop": min(REFERENCE, height - 1)}
    start, stop = override.get("start"), override.get("stop")
    if (type(start) is not int or type(stop) is not int
            or not 0 <= start < stop < height or stop - start < 2):
        raise ValueError("Invalid pre-pulse reference rows")
    reference_columns(override, width)
    return override


def calibrated_response(profile, times, wavelengths):
    centers = np.asarray(profile["centers_nm"])
    start = profile["first_column"]
    columns = slice(start, start + len(centers) * WIDTH)
    beta = np.asarray(profile["beta"], dtype=float)
    if (profile.get("model") != MODEL or profile.get("decay_edges_us") != list(DECAY_US)
            or not len(centers) or beta.shape != (len(DECAY_US), len(centers), 3)
            or not np.isfinite(beta).all() or not 0 <= start < columns.stop <= len(wavelengths)
            or not np.allclose(wavelengths[columns].reshape(-1, WIDTH).mean(1), centers, atol=.002)):
        raise ValueError("Photodiode profile does not match the recorded wavelength axis")
    return columns, beta @ basis(times).astype(float).T


def corrected_od(h, indices, read, reference=None, *, use_diode=True):
    """Pool adjacent pairs with the same spectral normalization in both modes."""
    if not all(key in h for key in ("background", "beam_on", "raw_data", "metadata")):
        raise ValueError("Select paired VD2 H5 with a recorded Bruit")
    region = reference_region(h, reference)
    rows = slice(region["start"], region["stop"])
    times, wave = h["timedelays"][:], h["wavelengths"][:]
    left, right = reference_columns(region, len(wave)) or (0, len(wave))
    machine = json.loads(h["metadata"].attrs.get("machine_before", "{}"))
    if use_diode:
        features = pulse_features(h)
        g = h["oscilloscope"]
        saved = json.loads(g["profile_json"][()]) if "profile_json" in g else None
        profile = profile_for(machine, json.loads(g.attrs["settings"]), saved)
        columns, response = calibrated_response(profile, times, wave)
        # Re-anchor the trained profile at the current operator-selected rows.
        response -= response[:, :, rows].mean(axis=-1, keepdims=True)
    else:
        valid = machine.get("spectral_valid_columns") or machine.get("spectral_calibration", {}).get("valid_columns")
        first, end = valid if valid is not None else (0, len(wave)-1)
        columns = slice(((first + WIDTH - 1) // WIDTH) * WIDTH, ((end + 1) // WIDTH) * WIDTH)
        if columns.stop <= columns.start:
            raise ValueError("No calibrated 16-column band in this recording")
    # Edge bands use only the operator-selected pixels, never light outside the box.
    pixels = np.arange(columns.start, columns.stop).reshape(-1, WIDTH)
    weights = ((pixels >= left) & (pixels < right)).astype(float)
    used = weights.any(1)
    if not used.any():
        raise ValueError("Spectral reference does not overlap the calibrated detector bands")
    weights /= np.maximum(1, weights.sum(1, keepdims=True))
    centers = (wave[pixels] * weights).sum(1)[used]
    dark = h["background"][columns].astype(float)
    roles = h["beam_on"][:]
    if len(roles) != len(h["raw_data"]):
        raise ValueError("Missing ABS/BASE labels")
    selected = set(indices)
    total_a = np.zeros((len(centers), len(times)))
    total_b = np.zeros_like(total_a)

    def spectrum(i):
        image = (read(i)[columns] - dark).reshape(len(pixels), WIDTH, len(times))
        data = np.einsum("ij,ijk->ik", weights, image)[used]
        if not np.all(data[:, rows].sum(1) > 0):
            raise ValueError("Insufficient light in the selected spectral reference")
        return data

    count = 0
    for i in range(0, len(roles)-1, 2):
        if i not in selected or i + 1 not in selected:
            continue
        if sorted(roles[i:i+2]) != [0, 1]:
            raise ValueError("Missing ABS/BASE labels")
        ia, ib = (i, i+1) if roles[i] else (i+1, i)
        a, b = spectrum(ia), spectrum(ib)
        b *= a[:, rows].sum(1, keepdims=True) / b[:, rows].sum(1, keepdims=True)
        if use_diode:
            delta = np.log(features[ia] / features[ib])
            b *= np.exp(np.einsum("i,ijk->jk", delta, response)[used])
        total_a += a
        total_b += b
        count += 1
    if not count or not np.all((total_a > 0) & (total_b > 0) & np.isfinite(total_a) & np.isfinite(total_b)):
        raise ValueError("No complete active pairs or insufficient light for spectral correction")
    return np.log10(total_b / total_a), centers, count
