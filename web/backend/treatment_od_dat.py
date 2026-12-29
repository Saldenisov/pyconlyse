"""OD DAT headers and orientation. The in-memory array is [wavelength, delay]."""

from pathlib import Path
from typing import Dict

import numpy as np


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
        try:
            table = np.loadtxt(str(file_path), dtype=float, ndmin=2)
        except OSError as exc:
            raise ValueError(f"Could not read OD DAT file '{file_path}'") from exc
        except ValueError as exc:
            raise ValueError(f"Could not parse OD DAT file '{file_path}'") from exc

        if table.ndim != 2 or table.shape[0] < 2 or table.shape[1] < 2:
            raise ValueError("OD DAT file must contain a header row, header column and data")

        row_header = np.asarray(table[0, 1:], dtype=float)
        col_header = np.asarray(table[1:, 0], dtype=float)
        body = np.asarray(table[1:, 1:], dtype=float)
        col_header_looks_like_wavelength = cls._axis_looks_like_wavelength(col_header)
        row_header_looks_like_wavelength = cls._axis_looks_like_wavelength(row_header)

        if row_header_looks_like_wavelength and not col_header_looks_like_wavelength:
            wavelengths = row_header
            timedelays = col_header
            data = body.transpose()
        else:
            wavelengths = col_header
            timedelays = row_header
            data = body

        if data.shape != (len(wavelengths), len(timedelays)):
            raise ValueError("OD DAT file axis headers do not match data shape")
        if not cls._is_monotonic(wavelengths):
            raise ValueError(f"OD DAT wavelength axis must be monotonic in '{file_path}'")
        return {
            "wavelengths": np.asarray(wavelengths, dtype=float),
            "timedelays": np.asarray(timedelays, dtype=float),
            "data": np.asarray(data, dtype=float),
        }

    @staticmethod
    def _axis_looks_like_wavelength(values: np.ndarray) -> bool:
        finite = np.asarray(values, dtype=float)
        finite = finite[np.isfinite(finite)]
        if finite.size == 0:
            return False
        minimum = float(np.min(finite))
        maximum = float(np.max(finite))
        return 150.0 <= minimum <= 2500.0 and 150.0 <= maximum <= 2500.0

    @staticmethod
    def _is_monotonic(values: np.ndarray) -> bool:
        if len(values) < 2:
            return True
        diffs = np.diff(np.asarray(values, dtype=float))
        return bool(np.all(diffs >= 0) or np.all(diffs <= 0))
