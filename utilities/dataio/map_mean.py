"""Average identically shaped detector maps in their original acquisition order."""

import numpy as np


class MapMean:
    """Match np.mean(stack, axis=0) without building the detector cube."""

    def __init__(self, first: np.ndarray):
        self._shape = first.shape
        self._dtype = first.dtype
        # NumPy reduces a contiguous single-pixel series pairwise. Keep those
        # scalar values only, so that cancellation follows the same order.
        self._scalars = [] if first.size == 1 else None
        if first.dtype.kind in "bui":
            precision = np.float64
        elif first.dtype.type is np.float16:
            precision = np.float32
        else:
            precision = first.dtype.newbyteorder("=")
        self._total = np.zeros_like(first, dtype=precision)
        self._count = 0
        self.add(first)

    def add(self, frame: np.ndarray) -> None:
        if frame.shape != self._shape:
            raise ValueError("all input arrays must have the same shape")
        if self._scalars is not None:
            self._scalars.append(frame.flat[0])
        else:
            np.add(self._total, frame, out=self._total)
        self._count += 1

    def mean(self) -> np.ndarray:
        if self._scalars is not None:
            values = np.asarray(self._scalars, dtype=self._dtype)
            return values.reshape((-1,) + self._shape).mean(axis=0)
        result = np.true_divide(self._total, self._count)
        if self._dtype.type is np.float16:
            return result.astype(np.float16)
        return result
