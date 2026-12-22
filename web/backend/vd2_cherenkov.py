"""Sample-specific VD2 timing and spectral windows, in detector row order."""
from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

import h5py
import numpy as np

from DeviceServers.cameras.hamamatsu_streak.live_display import OD_BACKGROUND_FRAMES
from web.backend.vd2_spectral_reference import detect_cherenkov, _noise, _runs
from vd2_publication import new_artifact
from vd2_project_manifest import fingerprint

REFERENCE_ROWS = 30
GUARD_ROWS = 10
MIN_ARRIVAL = REFERENCE_ROWS + GUARD_ROWS
TARGET_COUNTS = 10000
MAX_AUTO_GAIN = 30


def detector_image(image, shape):
    image = np.asarray(image, dtype=np.float32)
    if image.shape != shape or not np.isfinite(image).all():
        raise ValueError("Invalid VD2 detector frame")
    # Ignore a single hot pixel. Do not increase gain on a clipped response.
    if np.count_nonzero(image >= 65000) >= 4:
        raise ValueError("Detector near saturation. Reduce II-Gain or light before continuing.")
    return image


def gains_for_beam(limit):
    if limit < 20:
        raise ValueError("Cherenkov needs a verified II-Gain limit of at least 20")
    return sorted({20, min(25, limit), min(30, limit)})


def next_delay(delays_us, arrival, delay_e_s):
    """E starts the sweep. Advance it by a measured time difference, then remeasure."""
    times = np.asarray(delays_us, dtype=float)
    target = MIN_ARRIVAL + 4
    if (times.ndim != 1 or len(times) <= target or not np.isfinite(times).all()
            or np.any(np.diff(times) <= 0) or not 0 <= arrival < len(times)):
        raise ValueError("Invalid calibrated VD2 time axis")
    if arrival >= MIN_ARRIVAL:
        return None
    shift = Decimal(str(times[target] - times[arrival])) * Decimal("1e-6")
    current = Decimal(str(delay_e_s))
    quantum = Decimal("5e-12")
    proposed = ((current - shift) / quantum).to_integral_value() * quantum
    if not (0 < shift <= Decimal("5e-6") and 0 <= proposed < current):
        raise ValueError("Cannot place the pre-pulse window within the calibrated sweep")
    return format(proposed, "f")


def detect_in_calibration(image, dark, wavelengths, columns):
    lo, hi = sorted(map(int, columns))
    if not 0 <= lo < hi < len(wavelengths):
        raise ValueError("Invalid measured wavelength span")
    region = slice(lo, hi + 1)
    return detect_cherenkov(image[:, region], dark[:, region], wavelengths[region])


def lamp_reference(light, dark, wavelengths, pulse):
    """Choose 30 contiguous bright rows and a common contiguous spectral band."""
    arrival, band = pulse
    if arrival < MIN_ARRIVAL:
        raise ValueError("A verified 40-row pre-pulse interval is required")
    axis = np.asarray(wavelengths, dtype=float)
    columns = (axis >= band[0]) & (axis <= band[1])
    end = arrival - GUARD_ROWS
    diff = np.asarray(light, dtype=float) - dark
    threshold = 5 * _noise(dark, axis=0)
    # Require consistent light in at least 90% of the reference rows per column.
    lit = ((diff[:end] > threshold) & columns).astype(np.int32)
    sums = np.vstack([np.zeros((1, len(axis)), dtype=np.int32), np.cumsum(lit, axis=0)])
    windows = (sums[REFERENCE_ROWS:] - sums[:-REFERENCE_ROWS]) >= 27
    best = None
    for start, mask in enumerate(windows):
        for left, right in _runs(mask):
            if right - left < 4:
                continue
            stop = start + REFERENCE_ROWS
            section = diff[start:stop, left:right]
            if not np.all((section > threshold[left:right]).sum(axis=1) >= max(4, (right - left) // 2)):
                continue
            score = (right - left, float(np.median(section)), start)
            if best is None or score > best[0]:
                best = (score, start, stop, left, right)
    if best is None:
        raise ValueError("No illuminated 30-row reference with a 10-row guard in the Cherenkov band")
    _, start, stop, left, right = best
    low, high = sorted([float(axis[left]), float(axis[right - 1])])
    if not 0 < low < high:
        raise ValueError("Invalid spectral reference wavelength band")
    return dict(monitor_start=start, monitor_rows=stop, center_nm=(low + high) / 2,
                half_width_nm=(high - low) / 2)


def lamp_counts(image, wavelengths, band):
    axis = np.asarray(wavelengths, dtype=float)
    selected = (axis >= band[0]) & (axis <= band[1])
    if selected.sum() < 4:
        raise ValueError("Too few calibrated columns to measure lamp counts")
    return float(np.percentile(image[:, selected], 99))


def save_trace(root, sample, captures, metadata):
    """Publish a new, self-contained file. Never overwrite another sample's data."""
    root = Path(root).resolve(strict=True)
    folder = root / "_Cherenkov"
    folder.mkdir(exist_ok=True)
    if folder.resolve().parent != root or folder.is_symlink():
        raise ValueError("Invalid Cherenkov folder")
    output = folder / f"{sample[:80]}_{uuid4().hex}.h5"
    with new_artifact(output) as temporary, h5py.File(temporary, "w") as h:
        h.attrs.update(schema="vd2-cherenkov-v1", sample=sample, frames_per_mean=OD_BACKGROUND_FRAMES,
                       axis_order="time,wavelength", summary=json.dumps(metadata, allow_nan=False))
        for index, capture in enumerate(captures):
            g = h.create_group(f"pass_{index+1}")
            for name in ("wavelengths", "timedelays", "dark", "beam", "light", "lamp_dark"):
                if name in capture:
                    g.create_dataset(name, data=capture[name], compression="lzf")
            g["wavelengths"].attrs["unit"] = "nm"
            g["timedelays"].attrs["unit"] = "us"
            g["signal"] = g["beam"][:] - g["dark"][:]
            g.attrs["result"] = json.dumps(capture["result"], allow_nan=False)
            g.attrs["configuration"] = json.dumps(capture["configuration"], allow_nan=False)
    return dict(metadata, path=output.relative_to(root).as_posix(), **fingerprint(output))
