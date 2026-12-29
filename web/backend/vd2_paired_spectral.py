"""Streaming VD2 OD from sums of individually corrected 10 Hz pairs."""
import math

import numpy as np

from vd2_paired_analysis import BLOCK_PAIRS, MIN_BLOCKS


METHOD = "pair_cubic_pool"
PRECISION_AXES = ("kinetics", "spectrum", "both")
TRACE_UPDATE_PAIRS = 5


def _od(absorption, base, *, out=None, order="K"):
    """Report mOD, preserving the original ratio, log and scaling order."""
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.divide(base, absorption, out=out, order=order)
        np.log10(ratio, out=ratio)
        ratio *= 1000
        ratio[~((absorption > 0) & (base > 0))] = np.nan
    return ratio


def _region(columns, rows):
    """Use views for rectangular selections, exact indices for irregular axes."""
    x, y = np.flatnonzero(columns), np.flatnonzero(rows)
    if x[-1] - x[0] + 1 == len(x) and y[-1] - y[0] + 1 == len(y):
        return slice(x[0], x[-1] + 1), slice(y[0], y[-1] + 1)
    return np.ix_(x, y)


def _fit_gain(design, absorption, base, columns=None):
    valid = (absorption > 0) & (base > 0) & np.isfinite(absorption) & np.isfinite(base)
    if columns is not None:
        valid &= columns
    if valid.sum() < 4:
        raise ValueError("Lamp-reference window needs positive counts at four or more calibrated wavelengths")
    x = design[valid]
    y = np.log10(absorption[valid] / base[valid])
    coefficients = np.linalg.lstsq(x, y, rcond=None)[0]
    for _ in range(4):
        residual = y - x @ coefficients
        median = np.median(residual)
        scale = 1.4826 * np.median(np.abs(residual - median))
        if scale < 1e-12:
            break
        weight = np.maximum(1 - ((residual - median) / (4.685 * scale)) ** 2, 0)
        if np.count_nonzero(weight) < 4:
            break
        coefficients = np.linalg.lstsq(x * weight[:, None], y * weight, rcond=None)[0]
    if columns is not None:
        selected = np.flatnonzero(columns)
        design = design[np.clip(np.arange(len(design)), selected[0], selected[-1])]
    with np.errstate(over="ignore", under="ignore"):
        gain = np.power(10.0, design @ coefficients)
    if not np.isfinite(gain).all() or np.any(gain <= 0):
        raise ValueError("Lamp-reference window produced an invalid spectral gain")
    return gain


class SpectralPairAnalysis:
    """Accumulate two detector maps and keep only ROI traces for block SE."""

    def __init__(self, background, wavelengths, delays, band, delay_range=None,
                 precision_axis="kinetics", calibrated_columns=None, restrict_reference=False, *, roi=None):
        if calibrated_columns is None:
            calibrated_columns = (0, len(wavelengths) - 1)
        first, last = sorted(calibrated_columns)
        self.calibrated = slice(first, last + 1)
        wave = np.asarray(wavelengths, dtype=float)[self.calibrated]
        if len(wave) < 4 or not np.isfinite(wave).all() or not (
            np.all(np.diff(wave) > 0) or np.all(np.diff(wave) < 0)
        ):
            raise ValueError("Spectral correction requires at least four monotonic calibrated wavelengths")
        self.columns = band.columns(wave)
        self.reference_columns = self.columns if restrict_reference else None
        self.reference_rows = slice(band.monitor_start, band.monitor_rows)
        delays = np.asarray(delays, dtype=float)
        post_reference = delays[band.monitor_rows:]
        if not len(post_reference) or not np.isfinite(delays).all():
            raise ValueError("No calibrated delays remain after the lamp-reference rows")
        self.rows = np.arange(len(delays)) >= band.monitor_rows
        if delay_range is not None:
            low, high = delay_range
            if low < post_reference.min() or high > post_reference.max():
                raise ValueError("Select a delay range inside the camera time axis after the lamp-reference rows")
            self.rows &= (delays >= low) & (delays <= high)
        if roi is not None:
            if (roi.width, roi.height) != background.shape:
                raise ValueError("Draw the OD region on a preview with the current camera geometry")
            columns = np.arange(first, last + 1)
            self.columns = (columns >= roi.x0) & (columns <= roi.x1)
            if not self.columns.any():
                raise ValueError("Select an OD region within the calibrated wavelength range")
            rows = np.arange(len(delays))
            self.rows &= (rows >= roi.y0) & (rows <= roi.y1)
            if not self.rows.any():
                raise ValueError("Select an OD region with rows after the spectral reference and within the delay range")
        self.wavelengths = wave[self.columns]
        self.time = delays[self.rows]
        if not len(self.time):
            raise ValueError("Selected delay range contains no detector rows")
        self.precision_axis = precision_axis
        self._design = np.polynomial.polynomial.polyvander(2 * (wave - wave.min()) / np.ptp(wave) - 1, 3)
        self._shape = background.shape
        self._background = background[self.calibrated]
        self._total = np.zeros((2, *self._background.shape), dtype=float)
        self._region = _region(self.columns, self.rows)
        self._block = np.zeros((2, len(self.wavelengths), len(self.time)), dtype=float)
        self._previous_block = None
        self._short = []
        self._long = []
        self._errors_dirty = False
        self.pairs_used = 0
        self.values = self.errors = self.spectrum = self.spectrum_errors = None
        self.estimate_mod = self.error_mod = self.kinetics_error_mod = self.spectrum_error_mod = None

    def _traces(self, sums, *, wavelength_first=False):
        absorption, base = sums

        def integrated(plane):
            # Only the cumulative profile used wavelength-first storage.
            # Keep its reduction order with one transient plane at a time.
            if wavelength_first:
                plane = np.asfortranarray(plane)
            return plane.sum(axis=0)

        kinetics = _od(integrated(absorption), integrated(base))
        order = "F" if wavelength_first else "K"
        spectrum = _od(absorption, base, order=order).mean(axis=1)
        return kinetics, spectrum

    def add(self, absorption, base):
        if absorption.shape != self._shape or base.shape != self._shape:
            raise ValueError("ABS and BASE frame dimensions must match Bruit")
        self._accumulate(absorption, base)
        self.pairs_used += 1
        if self.pairs_used % BLOCK_PAIRS:
            return False
        self._short.append(self._traces(self._block))
        if self._previous_block is None:
            self._previous_block = self._block.copy()
        else:
            self._previous_block += self._block
            self._long.append(self._traces(self._previous_block))
            self._previous_block = None
        self._block.fill(0)
        self._errors_dirty = True
        return True

    def _accumulate(self, absorption, base):
        # Release both corrected frames before building the 20/40-pair traces.
        ref = self.reference_rows
        a = absorption[self.calibrated] - self._background
        b = base[self.calibrated] - self._background
        gain = _fit_gain(
            self._design,
            a[:, ref].sum(axis=1),
            b[:, ref].sum(axis=1),
            self.reference_columns,
        )
        b *= gain[:, None]
        self._total[0] += a
        self._total[1] += b
        self._block[0] += a[self._region]
        self._block[1] += b[self._region]

    def calculate(self):
        if not self.pairs_used:
            return
        region = (plane[self._region] for plane in self._total)
        self.values, self.spectrum = self._traces(region, wavelength_first=True)
        self.estimate_mod = float(self.values.mean()) if np.isfinite(self.values).all() else None
        if self._errors_dirty and len(self._short) >= MIN_BLOCKS:
            # Independent contiguous 20/40-pair blocks. The shared BRUIT is fixed.
            short = (np.std(trace, axis=0, ddof=1) / math.sqrt(len(trace)) for trace in zip(*self._short))
            long = (np.std(trace, axis=0, ddof=1) / math.sqrt(len(trace)) for trace in zip(*self._long))
            self.errors, self.spectrum_errors = (np.maximum(a, b) for a, b in zip(short, long))
            self._errors_dirty = False
        self.kinetics_error_mod = self._maximum_error(self.values, self.errors)
        self.spectrum_error_mod = self._maximum_error(self.spectrum, self.spectrum_errors)
        errors = {"kinetics": self.kinetics_error_mod, "spectrum": self.spectrum_error_mod}
        selected = tuple(errors.values()) if self.precision_axis == "both" else (errors[self.precision_axis],)
        self.error_mod = max(selected) if all(value is not None for value in selected) else None

    @staticmethod
    def _maximum_error(values, errors):
        if errors is not None and np.isfinite(values).all() and np.isfinite(errors).all():
            return float(errors.max())
        return None

    def corrected_map(self):
        """Return OD in detector coordinates, matching the ordinary H5 map."""
        result = np.full(self._shape, np.nan)
        selected = result[self.calibrated]
        _od(*self._total, out=selected)
        selected /= 1000
        return result
