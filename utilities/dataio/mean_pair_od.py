"""Average optical density at each pixel over valid camera pairs only."""

import numpy as np


class MeanPairOD:
    """Accumulate in acquisition order. Only the two strip buffers hold logarithms."""

    def __init__(self, shape, *, pair_limit=None):
        if len(shape) != 2 or not all(shape):
            raise ValueError("Expected nonempty 2D detector maps")
        self.total = np.zeros(shape, dtype=float)
        # H5 knows the number of complete pairs. HIS streams have no reliable bound.
        dtype = np.min_scalar_type(pair_limit) if pair_limit is not None else np.uint64
        self.counts = np.zeros(shape, dtype=dtype)
        self.limit = pair_limit
        self.seen = 0
        rows = min(shape[0], max(1, 32768 // shape[1]))
        self.absorption = np.empty((rows, shape[1]), dtype=float)
        self.base = np.empty_like(self.absorption)

    def add(self, absorption, base, noise):
        if self.limit is not None and self.seen >= self.limit:
            raise ValueError("More camera pairs than expected")
        if absorption.shape != self.total.shape or base.shape != self.total.shape:
            raise ValueError("All paired detector maps must have the same shape")
        if noise is not None and noise.shape != self.total.shape:
            raise ValueError("Averaged NOISE shape does not match HIS map shape")
        rows = len(self.absorption)
        for start in range(0, len(absorption), rows):
            part = slice(start, start + rows)
            total = self.total[part]
            a = self.absorption[: len(total)]
            b = self.base[: len(total)]
            if noise is None:
                a[:] = absorption[part]
                b[:] = base[part]
            else:
                np.subtract(absorption[part], noise[part], out=a, dtype=float)
                np.subtract(base[part], noise[part], out=b, dtype=float)

            valid = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0)
            # Taking separate logs avoids overflow for extreme positive counts.
            if valid.all():
                np.log10(a, out=a)
                np.log10(b, out=b)
                total += np.subtract(b, a, out=b)
            else:
                np.log10(a, out=a, where=valid)
                np.log10(b, out=b, where=valid)
                np.subtract(b, a, out=b, where=valid)
                np.add(total, b, out=total, where=valid)
            self.counts[part] += valid
        self.seen += 1

    def finish(self):
        """Finalize in place and transfer the accumulated map to the caller."""
        valid = self.counts > 0
        np.divide(self.total, self.counts, out=self.total, where=valid)
        self.total[~valid] = np.nan
        return self.total
