"""Estimate VD2 optical density using pre-signal spectral references."""

from collections import OrderedDict
from contextlib import contextmanager
import json

import h5py
import numpy as np
from scipy.ndimage import gaussian_filter1d

from .h5_opener import H5Opener


SPECTRAL_SUM = "matched_spectral_sum"
SPECTRAL_INDIVIDUAL = "matched_spectral_individual"
SPECTRAL_MODES = (SPECTRAL_SUM, SPECTRAL_INDIVIDUAL)
MATCH_WINDOW = 20


def reference_window(value, source):
    if not isinstance(value, dict) or value.get("source") != str(source):
        raise ValueError("Select the pre-pulse reference window on the current ABS preview")
    start, stop = value.get("start"), value.get("stop")
    if type(start) is not int or type(stop) is not int or not 0 <= start < stop:
        raise ValueError("Invalid pre-pulse reference window")
    return start, stop


def reference_columns(value, width):
    first, last = value.get("column_start"), value.get("column_stop")
    if first is None and last is None:
        return None
    if type(first) is not int or type(last) is not int or not 0 <= first < last <= width:
        raise ValueError("Invalid spectral-reference wavelength columns")
    return first, last


def recorded_paired_reference(metadata, height, width):
    stored = metadata.get("spectral_reference")
    if stored:
        value = json.loads(stored)
        if not isinstance(value, dict):
            raise ValueError("Invalid spectral reference in paired H5")
    else:
        configuration = json.loads(metadata.get("configuration", "{}"))
        band = configuration.get("band") if isinstance(configuration, dict) else None
        if not isinstance(band, dict):
            return None
        value = {"start": band.get("monitor_start", 0), "stop": band.get("monitor_rows")}
    start, stop = value.get("start"), value.get("stop")
    if type(start) is not int or type(stop) is not int or not 0 <= start < stop < height or stop - start < 2:
        if stored:
            raise ValueError("Invalid spectral-reference time rows in paired H5")
        return None
    return {**value, "start": start, "stop": stop} if reference_columns(value, width) else {"start": start, "stop": stop}


@contextmanager
def maps(opener, path, info, h5py, include_excluded=False):
    if H5Opener is not None and isinstance(opener, H5Opener):
        with h5py.File(path, "r") as handle:
            raw = handle["raw_data"]
            mask = opener._selection_mask(handle, len(raw))
            indices = np.flatnonzero(mask) if not include_excluded else np.arange(len(raw))
            yield indices, lambda index: opener._reorient_data2d(raw[index], info), handle
        return

    def read(index):
        measurement, error = opener.read_map(path, int(index))
        if not measurement:
            raise ValueError(error or f"Could not read frame {index + 1}")
        data = np.asarray(measurement.data)
        if path.suffix.lower() == ".his" and data.dtype.kind == "i":
            return data.view(data.dtype.str.replace("i", "u"))
        return data

    yield np.arange(info.number_maps), read, None


def calculate(abs_frames, base_frames, noise, mode, log_ratio, window, frame_stride=None, column_window=None):
    """The ABS frames only receive the common BRUIT subtraction."""
    a_ids, read_abs = abs_frames
    b_ids, read_base = base_frames
    if not len(a_ids) or not len(b_ids):
        raise ValueError("Brightness matching requires active ABS and BASE frames")
    start, stop = window
    if noise.ndim != 2 or not 0 <= start < stop < noise.shape[1]:
        raise ValueError("The reference window must end before the last time row")
    rows = slice(start, stop)
    columns = slice(*column_window) if column_window else slice(None)

    def reference(image):
        if image.shape != noise.shape:
            raise ValueError("ABS, BASE and BRUIT frame shapes do not match")
        spectrum = (image[columns, rows] - noise[columns, rows]).sum(axis=1)
        return spectrum.sum(), gaussian_filter1d(spectrum, 5, mode="nearest")

    base_references = {index: reference(read_base(index)) for index in b_ids}
    b_ids = np.array([i for i in b_ids if np.isfinite(base_references[i][0])
                      and base_references[i][0] > 0], dtype=int)
    if not len(b_ids):
        raise ValueError("BASE has no positive intensity in the selected reference window")
    brightness = np.log([base_references[i][0] for i in b_ids])
    if frame_stride is None:
        order = np.argsort(brightness, kind="stable")
        brightness, b_ids = brightness[order], b_ids[order]
    individual = mode == SPECTRAL_INDIVIDUAL
    summed_base = np.zeros_like(noise, dtype=float)
    if individual:
        counts = np.zeros_like(summed_base, dtype=np.int64)
    else:
        summed_abs = np.zeros_like(summed_base)
        matched = False
    cache = OrderedDict()
    for index in a_ids:
        absorption = read_abs(index)
        intensity, spectrum = reference(absorption)
        if not np.isfinite(intensity) or intensity <= 0:
            continue
        target = np.log(intensity)
        if frame_stride is None:
            insertion = np.searchsorted(brightness, target)
            start, stop = max(0, insertion - 1), insertion + 1
        else:
            window = MATCH_WINDOW * frame_stride
            start, stop = np.searchsorted(b_ids, (index - window, index + window + 1))
        candidates = b_ids[start:stop]
        if not len(candidates):
            continue
        order = np.lexsort((np.abs(candidates - index), np.abs(brightness[start:stop] - target)))
        selected = candidates[order[0]]
        if selected not in cache:
            cache[selected] = read_base(selected)
            if len(cache) > 8:
                cache.popitem(last=False)
        cache.move_to_end(selected)
        base_spectrum = base_references[selected][1]
        valid_ref = (spectrum > 0) & (base_spectrum > 0) & np.isfinite(spectrum) & np.isfinite(base_spectrum)
        scale = np.divide(spectrum, base_spectrum, out=np.full_like(spectrum, np.nan), where=valid_ref)
        if column_window:
            first, last = column_window
            scale = np.pad(scale, (first, noise.shape[0] - last), mode="edge")
        a = absorption - noise
        b = (cache[selected] - noise) * scale[:, None]
        if individual:
            od = log_ratio(b, a)
            valid = np.isfinite(od)
            np.add(summed_base, od, out=summed_base, where=valid)
            counts += valid
        else:
            valid = np.isfinite(a) & np.isfinite(b)
            np.add(summed_abs, a, out=summed_abs, where=valid)
            np.add(summed_base, b, out=summed_base, where=valid)
            matched = matched or valid.any()
    if individual:
        matched = counts.any()
    if not matched:
        raise ValueError("No usable ABS/BASE matches in the selected reference window")
    if individual:
        return np.divide(summed_base, counts, out=np.full_like(summed_base, np.nan), where=counts > 0)
    return log_ratio(summed_base, summed_abs)


def paired_frames(indices, handle, first_abs):
    if handle is not None and "beam_on" in handle:
        roles = np.asarray(handle["beam_on"])
        if roles.shape != (len(handle["raw_data"]),):
            raise ValueError("Invalid beam phase labels in paired H5")
        return indices[roles[indices] == 1], indices[roles[indices] == 0]
    original = indices
    if handle is not None and "map_selection" not in handle:
        kept = H5Opener._kept_indices(handle)
        if kept is not None and kept.shape == (len(handle["raw_data"]),):
            original = kept[indices]
    is_abs = original % 2 == (0 if first_abs else 1)
    return indices[is_abs], indices[~is_abs]


def default_reference(handle):
    """Use the first 30 pre-pulse rows and the nominal 225 nm detector band."""
    wavelengths = np.asarray(handle["wavelengths"][:], dtype=float)
    height = len(handle["timedelays"])
    if height < 3 or len(wavelengths) < 4:
        raise ValueError("Spectral correction requires at least three time rows and four wavelengths")
    metadata = handle["metadata"].attrs
    machine = json.loads(metadata.get("machine_before", "{}"))
    values = (machine.get("streak_control") or {}).get("values") or {}
    center = values.get("wavelength_nm")
    if center is None:
        center = (wavelengths.min() + wavelengths.max()) / 2
    selected = np.flatnonzero(np.abs(wavelengths - float(center)) <= 112.5)
    if len(selected) < 4:
        raise ValueError("The default spectral reference covers fewer than four detector columns")
    return {"start": 0, "stop": min(30, height - 1), "column_start": int(selected[0]),
            "column_stop": int(selected[-1]) + 1}


def log10_ratio(numerator, denominator):
    numerator = np.asarray(numerator, dtype=float)
    denominator = np.asarray(denominator, dtype=float)
    if numerator.shape != denominator.shape:
        raise ValueError("Numerator and denominator shapes do not match")
    od = np.full(numerator.shape, np.nan)
    if od.size == 0:
        return od

    # Limit temporary storage to a strip. Keep the two logarithms separate:
    # taking log10 of a quotient can overflow on a valid intensity pair.
    num = np.atleast_1d(numerator)
    den = np.atleast_1d(denominator)
    out = np.atleast_1d(od)
    rows = max(1, 32_768 // num[0].size)
    scratch = np.empty_like(out[:rows])
    for first in range(0, len(out), rows):
        span = slice(first, first + rows)
        a, b, target = num[span], den[span], out[span]
        valid = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0)
        temp = scratch[:len(target)]
        if valid.all():
            np.log10(a, out=target)
            np.log10(b, out=temp)
            np.subtract(target, temp, out=target)
        else:
            target[valid] = np.log10(a[valid]) - np.log10(b[valid])
    return od


def has_paired_background(handle):
    return handle is not None and "beam_on" in handle and "background" in handle


def paired_reference(handle):
    reference = recorded_paired_reference(
        handle["metadata"].attrs, len(handle["timedelays"]), len(handle["wavelengths"]),
    )
    return reference if reference is not None else default_reference(handle)


def paired_od(handle, indices, read, mode, reference=None):
    """Calculate OD using the stored beam labels and the recorded mean Bruit."""
    noise = np.asarray(handle["background"], dtype=float)
    shape = (len(handle["wavelengths"]), len(handle["timedelays"]))
    if noise.shape != shape or not np.isfinite(noise).all():
        raise ValueError("Embedded Bruit does not match the paired H5 axes")
    abs_ids, base_ids = paired_frames(indices, handle, True)
    if not len(abs_ids) or not len(base_ids):
        raise ValueError("Paired H5 requires active ABS and BASE frames")
    if mode == "averaged":
        def average(ids):
            total = np.zeros_like(noise)
            for index in ids:
                total += read(index)
            return total / len(ids) - noise

        return log10_ratio(average(base_ids), average(abs_ids))
    if mode in SPECTRAL_MODES:
        reference = paired_reference(handle) if reference is None else reference
        return calculate((abs_ids, read), (base_ids, read), noise, mode, log10_ratio,
                         (reference["start"], reference["stop"]), frame_stride=2,
                         column_window=reference_columns(reference, noise.shape[0]))
    if mode != "individual":
        raise ValueError(f"Unsupported paired calculation mode {mode}")
    _, abs_matches, base_matches = np.intersect1d(abs_ids // 2, base_ids // 2, return_indices=True)
    if not len(abs_matches):
        raise ValueError("No complete active ABS/BASE pairs were found in the paired H5")
    total = np.zeros_like(noise)
    counts = np.zeros(noise.shape, dtype=np.int64)
    for a, b in zip(abs_ids[abs_matches], base_ids[base_matches]):
        od = log10_ratio(read(b) - noise, read(a) - noise)
        valid = np.isfinite(od)
        np.add(total, od, out=total, where=valid)
        counts += valid
    return np.divide(total, counts, out=np.full_like(total, np.nan), where=counts > 0)


def is_paired_h5(path):
    if path.suffix.lower() != ".h5":
        return False
    try:
        with h5py.File(path, "r") as handle:
            return has_paired_background(handle)
    except OSError:
        return False


def read_paired_od(path, mode):
    """Treat a paired acquisition without a Web server or a separate input selection."""
    opener = H5Opener()
    info = opener.read_critical_info(path)
    with maps(opener, path, info, h5py) as (indices, read, handle):
        return paired_od(handle, indices, read, mode), info
