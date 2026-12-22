"""Numerical operations on OD maps in [wavelength, delay] order.

Interpolation expects ascending wavelengths. Delay shifts repeat edge values.
No filesystem, session, or plotting dependencies.
"""

from typing import Dict, List, Optional

import numpy as np


def _validate_map_shape(waves: np.ndarray, values: np.ndarray) -> None:
    if values.ndim != 2:
        raise ValueError("OD map data must be a 2D wavelength-delay matrix")
    if values.shape[0] != waves.size:
        raise ValueError("OD map wavelength axis does not match data rows")


def integrated_wavelength_profile(
    wavelengths: np.ndarray,
    data: np.ndarray,
    wavelength_mask: np.ndarray,
) -> np.ndarray:
    waves = np.asarray(wavelengths, dtype=float)
    values = np.asarray(data, dtype=float)
    mask = np.asarray(wavelength_mask, dtype=bool)
    _validate_map_shape(waves, values)
    selected_waves = waves[mask]
    selected_values = values[mask]
    if selected_waves.size == 0:
        raise ValueError("Selected stitch region has no wavelength points")
    if selected_waves.size == 1:
        return selected_values[0]
    return np.trapz(selected_values, selected_waves, axis=0)


def stitch_overlap_wavelength_grid(
    start: float,
    end: float,
    *axes: np.ndarray,
) -> np.ndarray:
    lower = float(min(start, end))
    upper = float(max(start, end))
    if np.isclose(lower, upper):
        return np.asarray([lower], dtype=float)
    steps = []
    for axis in axes:
        values = np.asarray(axis, dtype=float)
        values = np.unique(values[np.isfinite(values)])
        if values.size < 2:
            continue
        diffs = np.diff(np.sort(values))
        diffs = diffs[diffs > 0]
        if diffs.size:
            steps.append(float(np.median(diffs)))
    step = min(steps) if steps else upper - lower
    if step <= 0:
        return np.asarray([lower, upper], dtype=float)
    grid = np.arange(lower, upper + step * 0.5, step, dtype=float)
    grid = grid[(grid >= lower - step * 1e-6) & (grid <= upper + step * 1e-6)]
    if grid.size == 0 or not np.isclose(grid[0], lower):
        grid = np.insert(grid, 0, lower)
    if not np.isclose(grid[-1], upper):
        grid = np.append(grid, upper)
    return np.unique(np.round(grid, decimals=10))


def interpolate_od_matrix(
    source_wavelengths: np.ndarray,
    source_data: np.ndarray,
    target_wavelengths: np.ndarray,
) -> np.ndarray:
    waves = np.asarray(source_wavelengths, dtype=float)
    values = np.asarray(source_data, dtype=float)
    target = np.asarray(target_wavelengths, dtype=float)
    _validate_map_shape(waves, values)
    return np.vstack([
        np.interp(target, waves, values[:, delay_index])
        for delay_index in range(values.shape[1])
    ]).transpose()


def shift_od_delay_axis(data: np.ndarray, shift_pixels: int) -> np.ndarray:
    shift = int(shift_pixels)
    source = np.asarray(data, dtype=float)
    if shift == 0 or source.ndim != 2 or source.shape[1] == 0:
        return source
    if abs(shift) >= source.shape[1]:
        fill_index = 0 if shift > 0 else source.shape[1] - 1
        return np.repeat(source[:, fill_index:fill_index + 1], source.shape[1], axis=1)

    shifted = np.empty_like(source)
    if shift > 0:
        shifted[:, :shift] = source[:, :1]
        shifted[:, shift:] = source[:, :-shift]
    else:
        offset = abs(shift)
        shifted[:, :-offset] = source[:, offset:]
        shifted[:, -offset:] = source[:, -1:]
    return shifted


def wavelength_region_mask(
    wavelengths: np.ndarray,
    time_regions: Optional[List[Dict[str, float]]] = None,
    default_min: Optional[float] = None,
    default_max: Optional[float] = None,
    side: Optional[str] = None,
) -> np.ndarray:
    waves = np.asarray(wavelengths, dtype=float)
    if waves.size == 0:
        raise ValueError("OD map has no wavelength axis")
    mask = np.zeros(waves.shape, dtype=bool)
    for region in time_regions or []:
        try:
            if side in {"left", "right"}:
                start = float(region.get(f"{side}_wavelength_start", region.get("wavelength_start")))
                end = float(region.get(f"{side}_wavelength_end", region.get("wavelength_end")))
            else:
                starts = [
                    region.get("wavelength_start"),
                    region.get("left_wavelength_start"),
                    region.get("right_wavelength_start"),
                ]
                ends = [
                    region.get("wavelength_end"),
                    region.get("left_wavelength_end"),
                    region.get("right_wavelength_end"),
                ]
                numeric_starts = [float(item) for item in starts if item is not None]
                numeric_ends = [float(item) for item in ends if item is not None]
                start = min(numeric_starts)
                end = max(numeric_ends)
        except (TypeError, ValueError, AttributeError):
            continue
        lower = min(start, end)
        upper = max(start, end)
        if default_min is not None:
            lower = max(lower, float(default_min))
        if default_max is not None:
            upper = min(upper, float(default_max))
        mask |= (waves >= lower) & (waves <= upper)
    if np.any(mask):
        return mask
    lower = float(default_min) if default_min is not None else float(np.min(waves))
    upper = float(default_max) if default_max is not None else float(np.max(waves))
    return (waves >= lower) & (waves <= upper)


def delay_region_indices(
    timedelays: np.ndarray,
    time_regions: Optional[List[Dict[str, float]]] = None,
) -> np.ndarray:
    delays = np.asarray(timedelays, dtype=float)
    if delays.size == 0:
        raise ValueError("OD map has no delay axis")
    if not time_regions:
        return np.arange(delays.size, dtype=int)

    selected = set()
    for region in time_regions:
        try:
            start = float(region.get("delay_start", region.get("start")))
            end = float(region.get("delay_end", region.get("end")))
        except (TypeError, ValueError, AttributeError):
            continue
        lower = min(start, end)
        upper = max(start, end)
        indices = np.flatnonzero((delays >= lower) & (delays <= upper))
        if indices.size == 0:
            nearest = int(np.argmin(np.abs(delays - ((lower + upper) / 2.0))))
            indices = np.asarray([nearest], dtype=int)
        selected.update(int(item) for item in indices)
    if not selected:
        return np.arange(delays.size, dtype=int)
    return np.asarray(sorted(selected), dtype=int)
