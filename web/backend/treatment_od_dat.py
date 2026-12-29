"""OD DAT headers and orientation. The in-memory array is [wavelength, delay]."""

from pathlib import Path
from typing import Dict

import numpy as np
from utilities.dataio.dat_table import (
    DatShapeError,
    axis_looks_like_wavelength,
    read_dat_table,
)


class ODDat:
    """Shared DAT reader and table layout used by preview, export and stitching."""

    @staticmethod
    def _build_od_dat_table(
        data: np.ndarray,
        wavelengths: np.ndarray,
        timedelays: np.ndarray,
    ) -> np.ndarray:
        payload = np.zeros((len(wavelengths) + 1, len(timedelays) + 1), dtype=float)
        payload[0, 1:] = np.asarray(timedelays, dtype=float)
        payload[1:, 0] = np.asarray(wavelengths, dtype=float)
        payload[1:, 1:] = np.asarray(data, dtype=float)
        return payload

    @classmethod
    def _read_od_dat(cls, file_path: Path) -> Dict[str, np.ndarray]:
        return cls._load_od_table(file_path, read_dat_table)

    def validate_dat_preview(self, path: Path) -> None:
        """Check the same strict numeric table that will supply the preview."""
        opener = self._get_opener(path)
        self._load_od_table(path, lambda p: opener.table(p, strict=True))

    @classmethod
    def _load_od_table(cls, file_path, read):
        try:
            table = read(file_path)
        except DatShapeError:
            raise
        except OSError as exc:
            raise ValueError(f"Could not read OD DAT file '{file_path}'") from exc
        except ValueError as exc:
            raise ValueError(f"Could not parse OD DAT file '{file_path}'") from exc
        wavelengths = table.wavelengths
        timedelays = table.timedelays
        data = table.data
        if data.shape != (len(wavelengths), len(timedelays)):
            raise ValueError("OD DAT file axis headers do not match data shape")
        if not cls._is_monotonic(wavelengths):
            raise ValueError(
                f"OD DAT wavelength axis must be monotonic in '{file_path}'"
            )
        return {
            "wavelengths": np.asarray(wavelengths, dtype=float),
            "timedelays": np.asarray(timedelays, dtype=float),
            "data": np.asarray(data, dtype=float),
        }

    _axis_looks_like_wavelength = staticmethod(axis_looks_like_wavelength)

    @staticmethod
    def _is_monotonic(values: np.ndarray) -> bool:
        if len(values) < 2:
            return True
        diffs = np.diff(np.asarray(values, dtype=float))
        return bool(np.all(diffs >= 0) or np.all(diffs <= 0))
