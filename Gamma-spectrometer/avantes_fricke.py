"""Calculate Fricke dose rates from a completed Avantes HDF5 run."""

from dataclasses import dataclass
from pathlib import Path

import h5py
import numpy as np

from avantes_h5 import SCHEMA_VERSION, optical_volume_ml


GY_PER_OD_AT_10_MM = 276.0
READOUT_NM = 304.0
MCR_BAND_NM = (280.0, 360.0)
BASELINE_BAND_NM = (790.0, 810.0)


@dataclass(frozen=True)
class FrickeRun:
    path: Path
    sample_name: str
    volume_ml: float
    diameter_mm: float
    path_mm: float
    times_s: np.ndarray
    wavelengths_nm: np.ndarray
    od: np.ndarray
    reference_times_s: np.ndarray
    reference_od: np.ndarray
    recorded_intervals_s: tuple
    timing_issue: str = ""


@dataclass(frozen=True)
class DoseRateFit:
    mean_gy_min: float
    window_gy_min: float
    fitted_od: np.ndarray


@dataclass(frozen=True)
class FrickeResult:
    mcr: DoseRateFit
    direct: DoseRateFit
    window_volume_ml: float
    geometry_factor: float
    gy_per_od: float
    exposure_min: np.ndarray
    segments: np.ndarray
    corrected_od: np.ndarray
    mcr_od: np.ndarray
    mcr_rmse_od: float


def recorded_intervals(entry, end_s):
    irradiation = entry.get("irradiation")
    if irradiation is None or "state" not in irradiation:
        return (), "No irradiation markers were saved. Enter the source-on intervals."
    if "dose_unknown_after_s" in irradiation.attrs:
        return (), "The irradiation timeline was interrupted. Enter the source-on intervals."
    state = irradiation["state"]
    count = int(state.attrs.get("committed_rows", len(state["time"])))
    times = state["time"][:count]
    values = state["value"][:count]
    if (len(times) != count or len(values) != count or not np.isfinite(times).all()
            or np.any(np.diff(times) < 0) or not np.isin(values, [0, 1]).all()):
        return (), "The irradiation markers are invalid. Enter the source-on intervals."
    intervals = []
    for start, stop, enabled in zip(times, np.r_[times[1:], end_s], values):
        if enabled and stop > start:
            if intervals and start == intervals[-1][1]:
                intervals[-1] = (intervals[-1][0], float(stop))
            else:
                intervals.append((float(start), float(stop)))
    if not intervals:
        return (), "No source-on time was recorded. Enter the source-on intervals."
    return tuple(intervals), ""


def read_fricke_run(path):
    path = Path(path)
    with h5py.File(path, "r") as file:
        if file.attrs.get("format") != "avantes-gamma" or file.attrs.get("version") != SCHEMA_VERSION:
            raise ValueError("Select a Gamma Avantes HDF5 v2 file.")
        entry = file["entry"]
        acquisition = entry["acquisition"]
        count = int(acquisition.attrs["committed_rows"])
        times = acquisition["time"][:count]
        wavelengths = entry["od_live/wavelength"][:]
        od = entry["od_live/od"][:count]
        if count < 4 or times.shape != (count,) or od.shape != (count, len(wavelengths)):
            raise ValueError("The file must contain at least four committed sample records.")
        if not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
            raise ValueError("Sample timestamps must be finite and strictly increasing.")
        if wavelengths.ndim != 1 or not np.isfinite(wavelengths).all() or np.any(np.diff(wavelengths) <= 0):
            raise ValueError("The wavelength axis must be finite and strictly increasing.")

        anchors = [entry[f"blanks/{key}"] for key in sorted(entry["blanks"])]
        if len(anchors) < 2 or not anchors[0]["initial"][()]:
            raise ValueError("Record the initial Reference and at least one Add Reference capture.")
        reference_times = np.array([anchor["anchor_time"][()] for anchor in anchors])
        reference_od = np.stack([anchor["od"][:] for anchor in anchors])
        if (reference_od.shape != (len(anchors), len(wavelengths))
                or not np.isfinite(reference_times).all() or np.any(np.diff(reference_times) <= 0)):
            raise ValueError("The saved reference spectra or timestamps are invalid.")

        end = np.nextafter(max(times[-1], reference_times[-1]), np.inf)
        intervals, issue = recorded_intervals(entry, end)
        sample = entry.get("sample", {})
        name = sample["name"].asstr()[()] if "name" in sample else ""
        geometry = [float(sample[key][()]) if key in sample else np.nan
                    for key in ("sample_volume", "window_diameter", "path_length")]
    return FrickeRun(path, name, *geometry, times, wavelengths, od, reference_times, reference_od, intervals, issue)


def exposure_clock(times_s, intervals_s):
    """Integrate source-on time and label the uninterrupted source-on segments."""
    if len(intervals_s) == 0:
        raise ValueError("Provide at least one source-on interval.")
    intervals = np.asarray(intervals_s, dtype=float)
    if (intervals.ndim != 2 or intervals.shape[1] != 2 or not np.isfinite(intervals).all()
            or np.any(intervals < 0) or np.any(intervals[:, 1] <= intervals[:, 0])
            or np.any(intervals[1:, 0] < intervals[:-1, 1])):
        raise ValueError("Enter chronological, non-overlapping source-on intervals with start before end.")
    active = np.zeros(len(times_s))
    segments = np.full(len(times_s), -1, dtype=int)
    for index, (start, stop) in enumerate(intervals):
        active += np.clip(times_s - start, 0, stop - start)
        segments[(times_s >= start) & (times_s < stop)] = index
    return active, segments


def correct_reference_drift(od, times, exposure, anchors, anchor_exposure, reference_od):
    left = np.clip(np.searchsorted(anchors, times, side="right") - 1, 0, len(anchors) - 2)
    right = left + 1
    span = anchor_exposure[right] - anchor_exposure[left]
    fraction = np.divide(exposure - anchor_exposure[left], span, out=np.zeros_like(exposure), where=span > 0)
    same_exposure = span == 0
    fraction[same_exposure] = ((times - anchors[left]) / (anchors[right] - anchors[left]))[same_exposure]
    fraction = np.where(times >= anchors[-1], 1.0, np.clip(fraction, 0.0, 1.0))[:, None]
    drift = reference_od - reference_od[0]
    interpolated = (1 - fraction) * drift[left] + fraction * drift[right]
    interpolated = np.where(fraction == 0, drift[left], interpolated)
    interpolated = np.where(fraction == 1, drift[right], interpolated)
    return od - interpolated


def center_by_segment(values, segments):
    centered = values.copy()
    for segment in np.unique(segments):
        rows = segments == segment
        centered[rows] -= values[rows].mean(axis=0)
    return centered


def readout_at_304(wavelengths, values):
    upper = np.searchsorted(wavelengths, READOUT_NM)
    if upper < len(wavelengths) and wavelengths[upper] == READOUT_NM:
        return values[:, upper]
    if not 0 < upper < len(wavelengths):
        raise ValueError("Valid wavelengths must bracket 304 nm.")
    fraction = (READOUT_NM - wavelengths[upper - 1]) / (wavelengths[upper] - wavelengths[upper - 1])
    return (1 - fraction) * values[:, upper - 1] + fraction * values[:, upper]


def fit_rate(signal, centered_time, segments, gy_per_od, geometry_factor):
    centered = center_by_segment(signal, segments)
    slope = np.dot(centered_time, centered) / np.dot(centered_time, centered_time)
    mean = float(slope * gy_per_od)
    return DoseRateFit(mean, mean * geometry_factor, signal - centered + slope * centered_time)


def reconstruct_rank_one(matrix, segments):
    """Solve the one-component MCR least-squares model with signed factors."""
    centered = center_by_segment(matrix, segments)
    left, singular, right = np.linalg.svd(centered, full_matrices=False)
    fitted = np.outer(left[:, 0] * singular[0], right[0])
    return matrix - centered + fitted, float(np.sqrt(np.mean((centered - fitted) ** 2)))


def calculate_dose_rate(run, *, volume_ml, diameter_mm, path_mm, irradiated_depth_mm, intervals_s,
                        gy_per_od_at_10_mm=GY_PER_OD_AT_10_MM, baseline=True, hold_last_reference=False):
    if any(not np.isfinite(value) or value <= 0 for value in
           (volume_ml, diameter_mm, path_mm, irradiated_depth_mm, gy_per_od_at_10_mm)):
        raise ValueError("Enter positive sample volume, aperture diameter, path length, depth and dose conversion.")
    window_volume = optical_volume_ml(diameter_mm, irradiated_depth_mm)
    if window_volume > volume_ml:
        raise ValueError("The calculated window volume exceeds the filled sample volume. Check the geometry.")
    factor = volume_ml / window_volume
    gy_per_od = gy_per_od_at_10_mm * 10 / path_mm

    exposure, segments = exposure_clock(run.times_s, intervals_s)
    anchor_exposure, _ = exposure_clock(run.reference_times_s, intervals_s)
    rows = (segments >= 0) & (run.times_s >= run.reference_times_s[0])
    if not hold_last_reference:
        rows &= run.times_s <= run.reference_times_s[-1]
    if not rows.any():
        raise ValueError("No spectra fall within both the source-on intervals and the reference coverage.")
    wavelengths = run.wavelengths_nm
    low, high = MCR_BAND_NM
    band = (wavelengths >= low) & (wavelengths <= high)
    od, references = run.od[rows], run.reference_od
    if baseline:
        low, high = BASELINE_BAND_NM
        baseline_band = (wavelengths >= low) & (wavelengths <= high)
        if not baseline_band.any() or not np.isfinite(references[:, baseline_band]).any(axis=1).all():
            raise ValueError("The references lack a 790-810 nm baseline. Uncheck baseline correction to continue.")
        valid_baseline = np.isfinite(od[:, baseline_band]).any(axis=1)
        rows[rows] = valid_baseline
        od = od[valid_baseline] - np.nanmedian(od[valid_baseline][:, baseline_band], axis=1)[:, None]
        references = references - np.nanmedian(references[:, baseline_band], axis=1)[:, None]
    wavelengths = wavelengths[band]
    corrected = correct_reference_drift(od[:, band], run.times_s[rows], exposure[rows], run.reference_times_s,
                                        anchor_exposure, references[:, band])
    direct_od = readout_at_304(wavelengths, corrected)
    valid = np.isfinite(direct_od)
    segments = segments[rows]
    ids, counts = np.unique(segments[valid], return_counts=True)
    valid &= np.isin(segments, ids[counts >= 2])
    segments = segments[valid]
    if valid.sum() <= len(np.unique(segments)) + 1:
        raise ValueError("Too few valid 304 nm samples to fit a slope. Check timing, references and saturation.")

    exposure_min = exposure[rows][valid] / 60
    centered_time = center_by_segment(exposure_min, segments)
    if not np.any(centered_time):
        raise ValueError("The included spectra have no source-on time span.")
    matrix = corrected[valid]
    finite_columns = np.isfinite(matrix).all(axis=0)
    matrix = matrix[:, finite_columns]
    if matrix.shape[1] < 2:
        raise ValueError("MCR requires at least two valid wavelengths in the 280-360 nm band.")
    reconstructed, rmse = reconstruct_rank_one(matrix, segments)
    mcr_od = readout_at_304(wavelengths[finite_columns], reconstructed)
    direct_od = direct_od[valid]
    return FrickeResult(
        fit_rate(mcr_od, centered_time, segments, gy_per_od, factor),
        fit_rate(direct_od, centered_time, segments, gy_per_od, factor),
        window_volume, factor, gy_per_od, exposure_min, segments, direct_od, mcr_od, rmse,
    )
