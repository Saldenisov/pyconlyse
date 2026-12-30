"""Blockwise DAT output for private wavelength-by-delay calculation results."""

from itertools import islice

import numpy as np


class DetectorTable:
    """Borrow one immutable result and add axis labels in small row blocks."""

    BLOCK_BYTES = 128 * 1024

    def __init__(self, wavelengths, delays, values):
        self.wavelengths = np.asarray(wavelengths, dtype=float)
        self.delays = np.asarray(delays, dtype=float)
        self.values = np.asarray(values)
        if (
            self.wavelengths.ndim != 1
            or self.delays.ndim != 1
            or self.values.shape != (self.wavelengths.size, self.delays.size)
        ):
            raise ValueError("Detector map does not match the DAT axes")
        self.shape = self.wavelengths.size + 1, self.delays.size + 1

    def _blocks(self):
        rows, columns = self.shape
        height = max(1, self.BLOCK_BYTES // (8 * columns))
        header = np.empty((1, columns))
        header[0, 0] = 0
        header[0, 1:] = self.delays
        yield header
        for start in range(0, rows - 1, height):
            stop = min(rows - 1, start + height)
            block = np.empty((stop - start, columns))
            block[:, 0] = self.wavelengths[start:stop]
            block[:, 1:] = self.values[start:stop]
            yield block

    def require_finite(self):
        if not all(np.isfinite(block).all() for block in self._blocks()):
            raise ValueError("Invalid fluorescence values or axes")

    def write(self, stream, precision):
        # Match the existing numpy.savetxt formatting and native line endings.
        pattern = "\t".join([precision] * self.shape[1]) + "\n"
        for block in self._blocks():
            stream.writelines(pattern % tuple(row.tolist()) for row in block)

    def matches(self, path):
        """Compare every numeric row, accepting legacy whitespace and comments."""
        with path.open("rb") as stream:
            rows = (line for line in stream if line.partition(b"#")[0].strip())
            for expected in self._blocks():
                lines = list(islice(rows, len(expected)))
                if len(lines) != len(expected):
                    return False
                try:
                    actual = np.loadtxt(lines, ndmin=2)
                except ValueError:
                    return False
                if not np.array_equal(expected, actual):
                    return False
            return next(rows, None) is None
