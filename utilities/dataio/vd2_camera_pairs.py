"""Read the selected physical VD2 flashes without changing phase membership."""

from math import prod

import numpy as np


class CameraFrames:
    """Single-frame reader with an optional bounded read of a shared H5 chunk."""

    MAX_PAIR_BYTES = 2 * 1024 * 1024

    def __init__(self, opener, raw, info):
        self.raw = raw
        self.info = info
        self.orient = opener._reorient_data2d
        depth = raw.chunks[0] if raw.chunks else 1
        size = prod(raw.shape[1:]) * raw.dtype.itemsize
        self.depth = depth if depth > 1 and 2 * size <= self.MAX_PAIR_BYTES else 1

    def __call__(self, index):
        return self.orient(self.raw[index], self.info)

    def shared_chunk(self, ia, ib):
        if self.depth == 1 or abs(ia - ib) != 1 or ia // self.depth != ib // self.depth:
            return None
        first = min(ia, ib)
        block = self.raw[first : first + 2]
        return self.orient(block[ia - first], self.info), self.orient(
            block[ib - first], self.info
        )


def read_pair(read, ia, ib):
    """Return ABS, BASE in role order after reading in acquisition order."""
    if isinstance(read, CameraFrames):
        frames = read.shared_chunk(ia, ib)
        if frames is not None:
            return frames
    if ia < ib:
        return read(ia), read(ib)
    base = read(ib)
    return read(ia), base


def average_phases(abs_ids, base_ids, read, noise):
    """Merge two ordered selections. Even incomplete pairs count in this mode."""
    if not len(abs_ids) or not len(base_ids):
        raise ValueError("No active frames in the selected phase")
    absorption = np.zeros_like(noise, dtype=float)
    base = np.zeros_like(noise, dtype=float)
    a = b = 0
    while a < len(abs_ids) and b < len(base_ids):
        ia, ib = int(abs_ids[a]), int(base_ids[b])
        if ia // 2 == ib // 2 and isinstance(read, CameraFrames):
            pair = read.shared_chunk(ia, ib)
            if pair is not None:
                absorption += pair[0]
                base += pair[1]
                del pair
                a += 1
                b += 1
                continue
        if ia < ib:
            absorption += read(ia)
            a += 1
        else:
            base += read(ib)
            b += 1
    for i in abs_ids[a:]:
        absorption += read(i)
    for i in base_ids[b:]:
        base += read(i)
    absorption /= len(abs_ids)
    base /= len(base_ids)
    absorption -= noise
    base -= noise
    return base, absorption
