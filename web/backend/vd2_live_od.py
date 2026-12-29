"""Dark reference and phase reduction for the VD2 camera display."""

from dataclasses import dataclass
from hashlib import sha256
import json
from time import monotonic, sleep

import numpy as np

from DeviceServers.cameras.hamamatsu_streak.live_display import LIVE_DISPLAY_HEADER, OD_BACKGROUND_FRAMES


@dataclass(frozen=True)
class DisplayBruit:
    key: str
    image: np.ndarray
    stream: str
    floor: int
    light_restored: bool


def background_key(state):
    config = state.get("preview_configuration")
    if not config:
        return None
    camera, optics = config["camera"], config["optics"]
    signature = (
        config["time_range"],
        {name: camera.get(name) for name in ("model", "serial", "roi", "exposure_ms", "mcp_gain")},
        {name: optics.get(name) for name in (
            "grating", "wavelength_nm", "active_input_slit_um", "focus_mirror", "exit_mirror")},
    )
    return sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()


def unpack_display(data, maps, expected):
    if len(data) < LIVE_DISPLAY_HEADER.size:
        raise RuntimeError("Incomplete DCAM display header")
    timestamp, stamp, width, height, count = LIVE_DISPLAY_HEADER.unpack_from(data)
    if (timestamp < 0 or stamp < 0 or not width or not height or count != expected
            or len(data) != LIVE_DISPLAY_HEADER.size + 4 * width * height * maps):
        raise RuntimeError("Invalid DCAM display data")
    image = np.frombuffer(data, dtype="<f4", offset=LIVE_DISPLAY_HEADER.size)
    return timestamp, stamp, width, height, image.reshape(maps, height, width)


def collect_background(ccd, *, checkpoint=None):
    # Exclude an exposure already in flight when darkness was confirmed.
    floor = int(ccd.SweepFrameCount) + 2
    deadline = monotonic() + 20
    while monotonic() < deadline:
        if checkpoint:
            checkpoint()
        encoding, data = ccd.ReadOpticalDensityFrames([OD_BACKGROUND_FRAMES, 0, 0, floor, 0])
        if encoding == "vd2-od-bruit-v1":
            _, _, _, _, images = unpack_display(data, 1, OD_BACKGROUND_FRAMES)
            return images[0]
        if encoding != "vd2-live-wait":
            raise RuntimeError("DCAM did not return the requested dark frames")
        sleep(.05)
    raise RuntimeError("Timed out waiting for ten dark camera frames")


def _reference_gain(means, background, calibration, spectral_reference):
    from vd2_paired_spectral import _fit_gain

    wavelengths = np.asarray(calibration.get("wavelengths", []), dtype=float)
    height, width = background.shape
    if wavelengths.shape != (width,) or not np.isfinite(wavelengths).all() or np.ptp(wavelengths) <= 0:
        raise ValueError("Spectral correction requires a calibrated wavelength axis")
    start, stop, center, bandwidth = spectral_reference
    if center is None:
        center = calibration.get("center_wavelength_nm")
        if center is None:
            center = (wavelengths.max() + wavelengths.min()) / 2
    stop = min(30, height - 1) if stop is None else stop
    if not 0 <= start < stop < height or stop - start < 2:
        raise ValueError("Select pre-pulse reference rows for spectral correction")
    columns = np.abs(wavelengths - center) <= bandwidth / 2
    design = np.polynomial.polynomial.polyvander(
        2 * (wavelengths - wavelengths.min()) / np.ptp(wavelengths) - 1, 3)
    # Sum one corrected plane at a time. Keep NumPy's original reduction
    # order, including for non-contiguous detector or dark-reference views.
    def total(plane):
        return (plane[start:stop] - background[start:stop]).sum(axis=0)

    return _fit_gain(design, total(means[0]), total(means[1]), columns)


def calculate_display_od(means, background, calibration, spectral_reference=None):
    if means.shape != (2, *background.shape):
        raise ValueError("The camera ROI changed. Measure the background again.")
    gain = None
    if spectral_reference is not None:
        gain = _reference_gain(means, background, calibration, spectral_reference)

    # Live supplies unaligned float32 planes. A paired run may supply a
    # transposed float64 dark reference. Keep NumPy's subtraction precision
    # and cast only at division, as in the full-frame reduction.
    result = np.full(background.shape, np.nan, dtype=np.float32)
    rows = max(1, 32_768 // max(1, background.shape[1]))
    # Local scratch is shared across strips, never across simultaneous viewers.
    scratch = np.empty((2, min(rows, len(background)), background.shape[1]),
                       dtype=np.result_type(means, background))
    for start in range(0, len(background), rows):
        block = slice(start, start + rows)
        dark = background[block]
        work = scratch[:, :len(dark)]
        np.subtract(means[:, block], dark, out=work)
        absorption, base = work
        if gain is not None:
            base *= gain
        valid = (absorption > 0) & (base > 0)
        target = result[block]
        np.divide(base, absorption, out=target, where=valid)
        np.log10(target, out=target, where=valid)
    result *= 1000
    return result


def display_od_profiles(image, bounds):
    x0, x1, y0, y1 = bounds
    roi = image[y0:y1 + 1, x0:x1 + 1]
    valid = np.isfinite(roi)

    def average(axis):
        count = valid.sum(axis=axis)
        total = roi.sum(axis=axis, where=valid, dtype=np.float64)
        means = np.divide(total, count, out=np.zeros_like(total), where=count > 0)
        return [round(float(mean), 3) if n else None for mean, n in zip(means, count)]

    return {"bounds": bounds, "spectrum": average(0), "kinetics": average(1)}
