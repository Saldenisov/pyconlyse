"""Band-integrated OD kinetics with shot matching and blockwise uncertainty."""
from dataclasses import dataclass
import math

import numpy as np

from vd2_paired_analysis import BLOCK_PAIRS, MIN_BLOCKS


METHODS = ("od_of_means", "mean_pair_od", "lamp_matched", "sam_od_of_means", "sam_matched")


@dataclass(frozen=True)
class SpectralBand:
    center_nm: float
    half_width_nm: float
    monitor_rows: int
    monitor_start: int = 0

    @classmethod
    def from_payload(cls, payload):
        required = {"center_nm", "half_width_nm", "monitor_rows"}
        if not isinstance(payload, dict) or set(payload) - {"monitor_start"} != required:
            raise ValueError("Select a wavelength, half-width, and number of lamp-reference rows")
        center, half, rows = (payload[key] for key in ("center_nm", "half_width_nm", "monitor_rows"))
        start = payload.get("monitor_start", 0)
        if (any(type(value) not in (int, float) or not math.isfinite(value) for value in (center, half))
                or not 0 < half < center <= 3000 or type(rows) is not int or not 1 <= rows <= 4096):
            raise ValueError("Invalid wavelength band or lamp-reference rows")
        if type(start) is not int or not 0 <= start < rows:
            raise ValueError("Invalid lamp-reference start row")
        return cls(float(center), float(half), rows, start)

    def columns(self, axis):
        axis = np.asarray(axis, dtype=float)
        low, high = self.center_nm - self.half_width_nm, self.center_nm + self.half_width_nm
        if low < axis.min() - 1e-8 or high > axis.max() + 1e-8:
            raise ValueError("Selected wavelength band is outside the calibrated detector")
        columns = (low - 1e-8 <= axis) & (axis <= high + 1e-8)
        if not columns.any():
            raise ValueError("Selected wavelength band contains no detector columns")
        return columns


def _sam(traces, percent):
    """Use the same mean time trace, angle and surface rules as Data Treatment."""
    reference = traces.mean(axis=0)
    norm = np.linalg.norm(traces, axis=1) * np.linalg.norm(reference)
    with np.errstate(divide="ignore", invalid="ignore"):
        cosine = (traces @ reference) / norm
        angle = np.degrees(np.arccos(np.clip(cosine, -1, 1)))
        surface = 100 * np.abs(traces.sum(axis=1) / reference.sum() - 1)
    return (angle <= 1) & (surface < percent)


def _match(abs_ids, base_ids, probe_a, probe_b):
    # Bounded search avoids quadratic memory and excludes distant intensity matches.
    matches = []
    for i in abs_ids:
        start, end = np.searchsorted(base_ids, (i - 20, i + 21))
        candidates = base_ids[start:end]
        candidates = candidates[np.isfinite(probe_b[candidates])]
        if not np.isfinite(probe_a[i]) or not len(candidates):
            return None
        closest = np.lexsort((np.abs(candidates - i), np.abs(probe_b[candidates] - probe_a[i])))[0]
        matches.append(candidates[closest])
    return np.asarray(matches, dtype=int)


def _pair_terms(absorption, base):
    if np.any(absorption <= 0) or np.any(base <= 0):
        return None
    return np.log10(base / absorption), 1 / absorption - 1 / base


def _scaled(terms, count):
    if terms is None:
        return None
    od, gradient = terms
    return 1000 * od, 1000 / math.log(10) * gradient, count


class _UnmatchedSums:
    """Keep ordered whole-run sums and OD for each complete uncertainty block."""

    def __init__(self, width, means):
        self.means = means
        self.total = np.zeros((2, width))
        self.block = np.zeros_like(self.total)
        self.count = 0
        self.blocks = []
        self.valid = True

    def _estimate(self, sums, count):
        terms = sums / count
        return _scaled(_pair_terms(*terms) if self.means else terms, count)

    def add(self, absorption, base):
        self.count += 1
        complete = self.count % BLOCK_PAIRS == 0
        if self.valid:
            terms = (absorption, base) if self.means else _pair_terms(absorption, base)
            if terms is None:
                # One nonpositive pair invalidates the entire mean of pair ODs.
                self.valid = False
                return complete
            for index, term in enumerate(terms):
                self.total[index] += term
                self.block[index] += term
            if complete:
                estimate = self._estimate(self.block, BLOCK_PAIRS)
                # For OD of means a bad block suppresses SE, but the whole
                # average can still become positive as more pairs arrive.
                self.blocks.append(None if estimate is None else estimate[0])
                self.block.fill(0)
        return complete

    def estimate(self):
        if self.valid and self.count:
            return self._estimate(self.total, self.count)
        return None


class KineticAnalysis:
    """Compute one OD value per delay and stop on the largest pointwise SE."""

    def __init__(self, background, wavelengths, timedelays, band, method, surface_percent, dark_blocks=(),
                 restrict_reference=False):
        self.columns = band.columns(wavelengths)
        if band.monitor_rows >= background.shape[1]:
            raise ValueError("Lamp-reference rows occupy the entire camera image")
        self.rows = slice(band.monitor_rows, None)
        self.time = timedelays[self.rows]
        self.background = background
        self.band_background = background[self.columns, self.rows].sum(axis=0)
        self.reference_rows = slice(band.monitor_start, band.monitor_rows)
        self.reference_columns = self.columns if restrict_reference else slice(None)
        self.probe_background = background[self.reference_columns, self.reference_rows].sum()
        self.method = method
        self.surface_percent = surface_percent
        self.dark_blocks = tuple(dark[self.columns, self.rows].sum(axis=0) for dark in dark_blocks)
        # For a single delay NumPy uses a pairwise reduction along the
        # contiguous axis. Keep its exact summation order in the batch path.
        self._sums = None
        if method in ("mean_pair_od", "od_of_means") and self.band_background.size > 1:
            self._sums = _UnmatchedSums(self.band_background.size, method == "od_of_means")
        self._sam = method.startswith("sam_")
        self._matched = method in ("lamp_matched", "sam_matched")
        self._a = []
        self._b = []
        self.values = self.errors = None
        self.estimate_mod = self.error_mod = None
        self.pairs_used = 0

    def _band(self, image):
        return image[self.columns, self.rows].sum(axis=0, dtype=float) - self.band_background

    def _features(self, image):
        band = self._band(image)
        probe = None
        if self._matched:
            intensity = image[self.reference_columns, self.reference_rows].sum(dtype=float) - self.probe_background
            probe = math.log(intensity) if intensity > 0 else np.nan
        trace = image.mean(axis=0, dtype=float) if self._sam else None
        return band, probe, trace

    def add(self, absorption, base):
        if self._sums is not None:
            return self._sums.add(self._band(absorption), self._band(base))
        self._a.append(self._features(absorption))
        self._b.append(self._features(base))
        return len(self._a) % BLOCK_PAIRS == 0

    def _estimate(self, a, b, probe_a, probe_b, trace_a, trace_b):
        if self._sam:
            i = np.flatnonzero(_sam(trace_a, self.surface_percent))
            j = np.flatnonzero(_sam(trace_b, self.surface_percent))
            if not len(i) or not len(j):
                return None
        else:
            i = j = np.arange(len(a))
        if self._matched:
            j = _match(i, j, probe_a, probe_b)
            if j is None:
                return None
        absorption = a[i] if self._sam else a
        base = b[j] if self._sam or self._matched else b
        count = min(len(absorption), len(base))
        if self.method in ("od_of_means", "sam_od_of_means", "sam_matched"):
            return _scaled(_pair_terms(absorption.mean(axis=0), base.mean(axis=0)), count)
        terms = _pair_terms(absorption, base)
        if terms is None:
            return None
        return _scaled((terms[0].mean(axis=0), terms[1].mean(axis=0)), count)

    def _batch_features(self):
        return tuple(
            np.asarray([row[index] for row in role]) if needed else None
            for index, needed in enumerate((True, self._matched, self._sam))
            for role in (self._a, self._b)
        )

    def calculate(self):
        self.values = self.errors = self.estimate_mod = self.error_mod = None
        self.pairs_used = 0
        if self._sums is not None:
            whole = self._sums.estimate()
            count = len(self._sums.blocks)
        elif self._a:
            features = self._batch_features()
            whole = self._estimate(*features)
            count = len(self._a) // BLOCK_PAIRS
        else:
            return
        if whole is None:
            return
        self.values, gradient, self.pairs_used = whole
        self.estimate_mod = float(self.values.mean())
        if count < MIN_BLOCKS or len(self.dark_blocks) < 4:
            return
        if self._sums is not None:
            if any(block is None for block in self._sums.blocks):
                return
            blocks = np.asarray(self._sums.blocks)
        else:
            blocks = []
            for start in range(0, count * BLOCK_PAIRS, BLOCK_PAIRS):
                estimate = self._estimate(*(x[start:start + BLOCK_PAIRS] if x is not None else None
                                            for x in features))
                if estimate is None:
                    return
                blocks.append(estimate[0])
            blocks = np.asarray(blocks)
        longer = blocks[:2 * (count // 2)].reshape(-1, 2, blocks.shape[-1]).mean(axis=1)
        short_error = blocks.std(axis=0, ddof=1) / math.sqrt(count)
        long_error = longer.std(axis=0, ddof=1) / math.sqrt(len(longer))
        dark_error = np.asarray(self.dark_blocks).std(axis=0, ddof=1) / math.sqrt(len(self.dark_blocks))
        self.errors = np.hypot(np.maximum(short_error, long_error), gradient * dark_error)
        self.error_mod = float(self.errors.max())
