"""Reduce contiguous detector frames for the VD2 Live visualization."""

import struct

import numpy as np


MAX_LIVE_AVERAGE = 16
OD_BACKGROUND_FRAMES = 10
LIVE_DISPLAY_HEADER = struct.Struct("<qqHHB")


def mean_counts(images, *, out=None):
    """Average one detector window without materializing a stack of all frames."""
    # The validated camera supplies uint16. A sum of at most 16 such counts
    # fits exactly in float32. Keep NumPy's reduction for other input types.
    if not images or any(image.dtype != np.uint16 for image in images):
        return np.mean(images, axis=0, dtype=np.float32, out=out)
    first = images[0]
    if out is None:
        out = np.empty(first.shape, dtype=np.float32)
    if any(image.shape != out.shape for image in images):
        raise ValueError("Detector frames must have identical shapes")
    np.copyto(out, first)
    for image in images[1:]:
        np.add(out, image, out=out)
    if len(images) > 1:
        out /= len(images)
    return out


def detector_bytes(header, image):
    """Pack raw detector counts and the header in one immutable Tango buffer."""
    return b"".join((header, memoryview(np.ascontiguousarray(image, dtype="<u2"))))


def display_bytes(header, image):
    """Build the single DevEncoded byte string directly from C-order pixels."""
    return b"".join((header, memoryview(np.ascontiguousarray(image, dtype="<f4"))))


def alternating_means(usable, window, phase_start, first_abs, *, require_full=True):
    pairs = []
    for (number, first), (following, second) in zip(usable, usable[1:]):
        if (number - phase_start) % 2 == 0 and following == number + 1:
            pairs.append((first, second))
    if not pairs or (require_full and len(pairs) < window):
        return None
    pairs = pairs[-window:]
    absorption, base = (0, 1) if first_abs else (1, 0)
    means = np.empty((2, *pairs[0][0][2].shape), dtype=np.float32)
    for target, role in zip(means, (absorption, base)):
        mean_counts([pair[role][2] for pair in pairs], out=target)
    return pairs[-1][1], len(pairs), means


def reduce_live_display(frames, window, burst_start, first_abs, first_valid):
    start = max(burst_start, first_valid)
    usable = [(number, frame) for number, _, frame in frames if number >= start]
    if not usable:
        return None
    if not burst_start:
        used = usable[-window:]
        return used[-1][1], len(used), mean_counts([frame[2] for _, frame in used])
    reduced = alternating_means(usable, window, burst_start, first_abs, require_full=False)
    if reduced is None:
        return None
    frame, count, (absorption, base) = reduced
    valid = (absorption > 0) & (base > 0)
    od = np.full(absorption.shape, np.nan, dtype=np.float32)
    np.divide(base, absorption, out=od, where=valid)
    np.log10(od, out=od, where=valid)
    od *= 1000
    return frame, count, od
