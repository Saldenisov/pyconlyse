"""Metadata and a light-qualified peak from a saved V0 HDF5 recording."""

import json

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from pump_probe_v0_processing import TRANCON_GROUPS, V0_RAW_GROUPS

MIN_BASE_FRACTION = 0.03
MIN_LIGHT_COUNTS = 5.0
DARK_NOISE_MULTIPLIER = 5.0
PEAK_WIDTH = 3


def _range(axis):
    finite = axis[np.isfinite(axis)]
    return [float(finite.min()), float(finite.max())] if finite.size else None


def _light_floor(dark, base):
    valid_base = base[np.isfinite(base) & (base > 0)]
    if not valid_base.size:
        return np.inf
    differences = np.diff(dark)
    differences = differences[np.isfinite(differences)]
    dark_noise = 0.0
    if differences.size:
        spread = np.median(np.abs(differences - np.median(differences)))
        dark_noise = float(1.4826 * spread / np.sqrt(2))
    return max(MIN_LIGHT_COUNTS, DARK_NOISE_MULTIPLIER * dark_noise,
               MIN_BASE_FRACTION * float(np.percentile(valid_base, 98)))


def _light_mask(spectra, groups):
    if groups == TRANCON_GROUPS:
        bg_i, bg_ii, abs_i, abs_ii, base_i, base_ii = spectra
        tracks = ((bg_i, abs_i - bg_i, base_i - bg_i), (bg_ii, abs_ii - bg_ii, base_ii - bg_ii))
    elif groups == V0_RAW_GROUPS:
        bg1, ir1, is1, bg2, ir2, is2 = spectra
        tracks = ((bg1, ir1 - bg1, is1 - bg1), (bg2, ir2 - bg2, is2 - bg2))
    else:
        raise ValueError("The stored detector channels do not identify the illumination")
    valid = np.ones(spectra.shape[-1], dtype=bool)
    for dark, phase_a, phase_b in tracks:
        baseline = phase_b if groups == TRANCON_GROUPS else phase_a
        cutoff = _light_floor(dark, baseline)
        valid &= np.isfinite(phase_a) & np.isfinite(phase_b) & (phase_a >= cutoff) & (phase_b >= cutoff)
    return valid


def summarize_recording(handle):
    wavelengths = np.asarray(handle["wavelength_nm"], dtype=float)
    delays = np.asarray(handle["delay_ps"], dtype=float)
    counts = np.asarray(handle["frame_counts"], dtype=int)
    od = handle["od"]
    if (wavelengths.ndim != 1 or delays.ndim != 1 or counts.shape != delays.shape
            or od.shape != (wavelengths.size, delays.size)):
        raise ValueError("The recorded wavelength, delay and OD dimensions disagree")

    raw_status = handle.get("metadata/run_status")
    status = raw_status.asstr()[()] if raw_status is not None else ""
    if status in {"preparing", "running", "stopping"}:
        raise ValueError("Wait for the recording to finish")
    config = handle.get("metadata/config_json")
    settings = json.loads(config.asstr()[()]) if config is not None else {}
    usable = (counts > 0) & np.isfinite(delays)
    summary = {
        "sample_name": settings.get("sample_name"),
        "status": status,
        "wavelength_nm": _range(wavelengths),
        "delay_ps": _range(delays[usable]),
        "points": int(usable.sum()),
        "cycles": int(counts[usable].sum()),
        "illuminated_nm": [],
        "peak": None,
    }
    if (bool((settings.get("tango_profile") or {}).get("diagnostic_dark"))
            or "metadata/diagnostic_dark" in handle and bool(handle["metadata/diagnostic_dark"][()])):
        return {**summary, "peak_reason": "Dark diagnostic. Absorption cannot be reported."}
    if not usable.any():
        return {**summary, "peak_reason": "The recording has no accepted acquisition cycles."}

    group_names = handle.get("raw_group_names")
    groups = tuple(group_names.asstr()[:]) if group_names is not None else ()
    spectra = handle.get("mean_spectra")
    raw = handle.get("raw_data")
    has_means = spectra is not None and spectra.shape == (delays.size, len(groups), wavelengths.size)
    has_raw = (raw is not None and raw.ndim == 4 and raw.shape[:2] == (delays.size, len(groups))
               and raw.shape[-1] == wavelengths.size and np.all(counts[usable] <= raw.shape[2]))
    if groups not in (TRANCON_GROUPS, V0_RAW_GROUPS) or not (has_means or has_raw):
        return {**summary, "peak_reason": "Saved detector data are unavailable to verify illumination."}
    if wavelengths.size < PEAK_WIDTH:
        return {**summary, "peak_reason": "The recording contains too few acquired pixels."}

    illuminated = np.zeros(wavelengths.size, dtype=bool)
    finite_axis = np.isfinite(wavelengths)
    peak = None
    for point in np.flatnonzero(usable):
        mean_spectra = (np.asarray(spectra[point], dtype=float) if has_means else
                        np.asarray(raw[point, :, :counts[point]], dtype=float).mean(axis=1))
        light = finite_axis & _light_mask(mean_spectra, groups)
        light_windows = sliding_window_view(light, PEAK_WIDTH).all(axis=1)
        if not light_windows.any():
            continue
        centers = np.flatnonzero(light_windows)
        for offset in range(PEAK_WIDTH):
            illuminated[centers + offset] = True
        row = np.asarray(od[:, point], dtype=float)
        windows = sliding_window_view(row, PEAK_WIDTH)
        centers = np.flatnonzero(light_windows & np.isfinite(windows).all(axis=1))
        if not centers.size:
            continue
        local = np.median(windows[centers], axis=1)
        best = int(np.argmax(local))
        column = int(centers[best] + PEAK_WIDTH // 2)
        value = float(local[best])
        if peak is None or value > peak["od"]:
            peak = {"od": value, "wavelength_nm": float(wavelengths[column]),
                    "delay_ps": float(delays[point]), "cycles": int(counts[point])}
    indices = np.flatnonzero(illuminated)
    bands = np.split(indices, np.flatnonzero(np.diff(indices) > 1) + 1) if indices.size else []
    summary.update(illuminated_nm=[_range(wavelengths[band]) for band in bands], peak=peak)
    if peak is None:
        summary["peak_reason"] = "No finite OD across three adjacent illuminated wavelength pixels."
    return summary
