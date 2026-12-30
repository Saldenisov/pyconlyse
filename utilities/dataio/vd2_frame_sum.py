"""Chunk-aligned reductions for VD2 dark and fluorescence detector maps."""

import numpy as np

_TARGET_BYTES = 2 * 1024 * 1024


def add_frame_groups(raw, total, start, stop, group_size, *, cancelled=None):
    """Preserve the original grouping and addition order at every pixel.

    Read full H5 chunk rows to avoid decompressing a chunk twice per group.
    A single chunk row may exceed the target. For contiguous storage, keep
    ordinary frame groups sequential and split only large reads.
    """
    _, rows, columns = raw.shape
    if not rows or not columns:
        return True
    chunks = getattr(raw, "chunks", None)
    quantum = chunks[1] if chunks else 1
    for first in range(start, stop, group_size):
        last = min(stop, first + group_size)
        group_bytes = (last - first) * raw.dtype.itemsize * columns
        budget = _TARGET_BYTES // group_bytes
        if not chunks and group_bytes * rows <= 8 * _TARGET_BYTES:
            budget = rows
        step = max(1, budget // quantum) * quantum
        for row in range(0, rows, step):
            if cancelled is not None and cancelled():
                return False
            section = slice(row, min(row + step, rows))
            total[section] += raw[first:last, section, :].sum(axis=0, dtype=np.float64)
    return True


def frame_mean(raw, group_size):
    """Average one nonempty sequence without a second full-size output."""
    total = np.zeros(raw.shape[1:], dtype=np.float64)
    add_frame_groups(raw, total, 0, len(raw), group_size)
    total /= len(raw)
    return total
