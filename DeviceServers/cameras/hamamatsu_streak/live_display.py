"""Reduce contiguous detector frames for the VD2 Live visualization."""

import struct

import numpy as np


MAX_LIVE_AVERAGE = 16
OD_BACKGROUND_FRAMES = 10
LIVE_DISPLAY_HEADER = struct.Struct("<qqHHB")


def alternating_means(usable, window, phase_start, first_abs, *, require_full=True):
    pairs = []
    for (number, first), (following, second) in zip(usable, usable[1:]):
        if (number - phase_start) % 2 == 0 and following == number + 1:
            pairs.append((first, second))
    if not pairs or (require_full and len(pairs) < window):
        return None
    pairs = pairs[-window:]
    absorption, base = (0, 1) if first_abs else (1, 0)
    means = np.stack([
        np.mean([pair[role][2] for pair in pairs], axis=0, dtype=np.float32)
        for role in (absorption, base)
    ])
    return pairs[-1][1], len(pairs), means


def reduce_live_display(frames, window, burst_start, first_abs, first_valid):
    start = max(burst_start, first_valid)
    usable = [(number, frame) for number, _, frame in frames if number >= start]
    if not usable:
        return None
    if not burst_start:
        used = usable[-window:]
        return used[-1][1], len(used), np.mean([frame[2] for _, frame in used], axis=0, dtype=np.float32)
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
