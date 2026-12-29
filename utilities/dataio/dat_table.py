"""DAT detector tables shared by desktop readers and Web OD validation."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np


class DatShapeError(ValueError):
    """The numeric table has no complete map and axes."""


def axis_looks_like_wavelength(values):
    finite = values[np.isfinite(values)]
    return bool(finite.size and np.min(finite) >= 150 and np.max(finite) <= 2500)


@dataclass(frozen=True)
class DatTable:
    wavelengths: np.ndarray
    timedelays: np.ndarray
    data: np.ndarray
    skipped_header: bool


def read_dat_table(path: Path, *, allow_header=False) -> DatTable:
    skipped = False
    try:
        table = np.loadtxt(path, dtype=float, ndmin=2)
    except ValueError:
        if not allow_header:
            raise
        table = np.loadtxt(path, dtype=float, ndmin=2, skiprows=1)
        skipped = True
    if table.shape[0] < 2 or table.shape[1] < 2:
        raise DatShapeError(
            "OD DAT file must contain a header row, header column and data"
        )

    # A cached axis must never own an entire detector table through its base.
    delays = table[0, 1:].copy()
    waves = table[1:, 0].copy()
    data = table[1:, 1:]
    if axis_looks_like_wavelength(delays) and not axis_looks_like_wavelength(waves):
        waves, delays, data = delays, waves, data.T
    return DatTable(waves, delays, data, skipped)
