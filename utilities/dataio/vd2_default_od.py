"""Compute both standard OD exports from the same selected H5 frames."""

from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np

from . import vd2_spectral_od as od
from .h5_opener import H5Opener
from .map_mean import MapMean


class _Phase:
    """Preserve float64 paired sums and the original separate-file mean dtype."""

    def __init__(self, noise, paired, observe=None):
        self.total = np.zeros_like(noise) if paired else None
        self.mean = None
        self.observe = observe

    def add(self, index, frame):
        if self.observe is not None:
            self.observe(index, frame)
        if self.total is not None:
            self.total += frame
        elif self.mean is None:
            self.mean = MapMean(frame)
        else:
            self.mean.add(frame)

    def signal(self, count, noise):
        if self.total is not None:
            self.total /= count
            result = self.total
        else:
            result = np.asarray(self.mean.mean(), dtype=float)
            self.mean = None
        result -= noise
        return result


def _background(indices, read):
    """Spectral uses double precision even for a single-precision Bruit."""
    if not len(indices):
        raise ValueError("No active frames in the selected phase")
    first = read(indices[0])
    native = MapMean(first) if first.dtype.kind == "f" and first.itemsize < 8 else None
    total = np.array(first, dtype=float)
    del first
    for index in indices[1:]:
        frame = read(index)
        total += frame
        if native is not None:
            native.add(frame)
    total /= len(indices)
    return total, np.asarray(
        native.mean(), dtype=float
    ) if native is not None else total


def combined_od(
    abs_frames,
    base_frames,
    noise,
    reference,
    *,
    paired,
    average_noise=None,
    adjacent=None,
):
    """Collect the ordinary means before rejecting dim spectra or reusing a BASE."""
    absorption = _Phase(noise, paired, adjacent.add_abs if adjacent else None)
    base = _Phase(noise, paired, adjacent.add_base if adjacent else None)
    matched = od._matched_od(
        abs_frames,
        base_frames,
        noise,
        od.SPECTRAL_SUM,
        od.log10_ratio,
        (reference["start"], reference["stop"]),
        2 if paired else None,
        od.reference_columns(reference, noise.shape[0]),
        observe_abs=absorption.add,
        observe_base=base.add,
    )
    if average_noise is None:
        average_noise = noise
    averaged = od.log10_ratio(
        base.signal(len(base_frames[0]), average_noise),
        absorption.signal(len(abs_frames[0]), average_noise),
    )
    return averaged, matched


def standard_exports(paths, paired, *, with_binned=False):
    """Return maps, axes and provenance. Close all inputs before publication."""
    opener = H5Opener()
    adjacent = None
    with ExitStack() as stack:

        def open_phase(role):
            path = Path(paths[role])
            handle = stack.enter_context(h5py.File(path, "r"))
            info = opener.critical_info_from_handle(handle, path)
            return handle, info, od.h5_maps(opener, handle, info)

        if paired:
            handle, info, (indices, read) = open_phase("ABS+BASE")
            if not od.has_paired_background(handle):
                raise ValueError("Paired recording lacks an embedded background")
            reference = od.paired_reference(handle)
            noise, a_ids, b_ids = od.paired_inputs(handle, indices)
            if with_binned:
                from .vd2_adjacent_od import AdjacentOD

                adjacent = AdjacentOD(handle, indices, noise)
                if not adjacent.fits_window():
                    adjacent = None  # Use a separate pass for unusually wide detectors.
            averaged, matched = combined_od(
                (a_ids, read),
                (b_ids, read),
                noise,
                reference,
                paired=True,
                adjacent=adjacent,
            )
        else:
            handle, info, a = open_phase("ABS")
            reference = od.default_reference(handle)
            _, _, b = open_phase("BASE")
            _, _, dark = open_phase("NOISE")
            noise, average_noise = _background(*dark)
            averaged, matched = combined_od(
                a,
                b,
                noise,
                reference,
                paired=False,
                average_noise=average_noise,
            )
    outputs = {
        "averaged": (averaged, info, None),
        od.SPECTRAL_SUM: (matched, info, reference),
    }
    if adjacent is not None:
        for mode, result in adjacent.results():
            if isinstance(result, ValueError):
                outputs[mode] = result
            else:
                data, centers, pairs = result
                outputs[mode] = (
                    data,
                    binned_info(info, centers, pairs),
                    adjacent.reference,
                )
    return outputs


def binned_info(info, centers, pairs):
    """Axes and formatting for the 16-pixel spectral and photodiode results."""
    return SimpleNamespace(
        wavelengths=centers,
        wavelengths_length=len(centers),
        timedelays=info.timedelays,
        timedelays_length=info.timedelays_length,
        scaling_yunit=info.scaling_yunit,
        number_maps=pairs * 2,
        photodiode=True,
    )


def binned_exports(path):
    """Compute adjacent-pair corrections after releasing the standard OD maps."""
    from .vd2_photodiode import BASIC, MODE, corrected_od_both, reference_region

    opener = H5Opener()
    with h5py.File(path, "r") as handle:
        info = opener.critical_info_from_handle(handle, path)
        indices, read = od.h5_maps(opener, handle, info)
        reference = reference_region(handle)
        results = corrected_od_both(handle, indices, read, reference)
    return {
        mode: (data, binned_info(info, centers, pairs), reference)
        for mode, (data, centers, pairs) in zip((BASIC, MODE), results)
    }
