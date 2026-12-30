"""Keep a treatment input's axes, selection and pixels on one H5 handle."""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from treatment_h5_conversion import h5py
from utilities.dataio import vd2_spectral_od as od
from utilities.dataio.vd2_camera_pairs import average_phases
from utilities.dataio.vd2_default_od import binned_info


@dataclass(frozen=True)
class DetectorSource:
    path: Path
    opener: object
    info: object
    handle: object = None

    @contextmanager
    def frames(self, include_excluded):
        if self.handle is not None:
            yield od.h5_maps(self.opener, self.handle, self.info, include_excluded)
        else:
            with od.maps(
                self.opener, self.path, self.info, h5py, include_excluded
            ) as frames:
                yield frames[:2]

    def average(self, include_excluded=False):
        if self.handle is not None:
            return self.opener.average_from_handle(
                self.handle, self.info, include_excluded
            )
        return self.opener.average_map(self.path)

    def same_axes(self, other):
        return all(
            np.array_equal(getattr(self.info, key), getattr(other.info, key))
            for key in ("wavelengths", "timedelays")
        )

    def spectral_noise(self, include_excluded):
        # The spectral correction has always summed in double precision,
        # even when the ordinary average uses the camera's native float dtype.
        with self.frames(include_excluded) as (indices, read):
            if not len(indices):
                raise ValueError("No active frames in the selected phase")
            total = np.array(read(indices[0]), dtype=float)
            for index in indices[1:]:
                total += read(index)
            total /= len(indices)
            return total


@contextmanager
def open_source(service, path):
    if path.suffix.lower() != ".h5":
        opener, info = service._get_opener_and_info(path)
        yield DetectorSource(path, opener, info)
        return

    opener = service._get_opener(path)
    try:
        handle = h5py.File(path, "r")
    except OSError as exc:
        raise ValueError(f"Could not open H5 file '{path}'") from exc
    with handle:
        try:
            info = opener.critical_info_from_handle(handle, path)
        except (KeyError, OSError, TypeError, IndexError) as exc:
            raise ValueError(f"Could not read H5 axes from '{path}'") from exc
        yield DetectorSource(path, opener, info, handle)


def calculate_separate(absorption, base, dark, state):
    mode = state.get("calc_mode")
    include = bool(state.get("include_excluded_maps", False))
    if mode in od.SPECTRAL_MODES or all(
        s.handle is not None for s in (absorption, base, dark)
    ):
        if not absorption.same_axes(base) or not absorption.same_axes(dark):
            raise ValueError("ABS, BASE and BRUIT axes do not match")
    if mode in od.SPECTRAL_MODES:
        source = (state.get("path_sources") or {}).get("ABS") or str(absorption.path)
        reference = state.get("spectral_reference")
        window = od.reference_window(reference, source)
        noise = dark.spectral_noise(include)
        columns = od.reference_columns(reference, noise.shape[0])
        with absorption.frames(include) as a, base.frames(include) as b:
            return od.calculate(
                a, b, noise, mode, od.log10_ratio, window, column_window=columns
            )

    a = np.asarray(absorption.average(include), dtype=float)
    b = np.asarray(base.average(include), dtype=float)
    noise = np.asarray(dark.average(include), dtype=float)
    if a.shape != b.shape or a.shape != noise.shape:
        raise ValueError("ABS, BASE and NOISE shapes do not match")
    # H5 reductions own their buffers. Desktop readers may return cached maps.
    if absorption.handle is not None and base.handle is not None:
        a -= noise
        b -= noise
        del noise
        return od.log10_ratio(b, a)
    return od.log10_ratio(b - noise, a - noise)


def calculate_paired(service, signal, state):
    """Choose one correction while the ABS+BASE dataset is open."""
    mode = state.get("calc_mode")
    include = bool(state.get("include_excluded_maps", False))
    reference = state.get("spectral_reference")
    source = (state.get("path_sources") or {}).get("ABS+BASE") or str(signal.path)
    binned = mode in ("paired_spectral", "photodiode_2d")
    if binned and signal.handle is None:
        raise ValueError("This correction requires paired VD2 H5")

    with signal.frames(include) as (indices, read):
        if binned:
            from utilities.dataio.vd2_photodiode import corrected_od

            if reference is not None:
                od.reference_window(reference, source)
            result, centers, pairs = corrected_od(
                signal.handle,
                indices,
                read,
                reference,
                use_diode=mode == "photodiode_2d",
            )
            return result, binned_info(signal.info, centers, pairs), signal.path

        if od.has_paired_background(signal.handle):
            if mode in od.SPECTRAL_MODES and reference is not None:
                od.reference_window(reference, source)
            result = od.paired_od(signal.handle, indices, read, mode, reference)
            return result, signal.info, signal.path

        if mode not in ("averaged", *od.SPECTRAL_MODES):
            raise ValueError("Selected file type does not support paired HIS maps")
        with open_source(service, service._require_path(state, "NOISE")) as dark:
            if not signal.same_axes(dark):
                raise ValueError("BRUIT axes do not match the paired data")
            noise = dark.spectral_noise(include)
        first_abs = bool(state.get("first_map_with_electrons", True))
        a, b = od.paired_frames(indices, signal.handle, first_abs)
        if mode == "averaged":
            result = od.log10_ratio(*average_phases(a, b, read, noise))
        else:
            result = od.calculate(
                (a, read),
                (b, read),
                noise,
                mode,
                od.log10_ratio,
                od.reference_window(reference, source),
                frame_stride=2,
                column_window=od.reference_columns(reference, noise.shape[0]),
            )
        return result, signal.info, signal.path
