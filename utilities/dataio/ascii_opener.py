"""
Created on 23 avr. 2015

@author: saldenisov
"""

# import logging
import logging
from pathlib import Path
from typing import Tuple, Union

from utilities.dataio.dat_table import axis_looks_like_wavelength, read_dat_table
from utilities.dataio.opener import CriticalInfo, Opener
from utilities.datastructures.mes_independent.measurments_dataclass import Measurement
from utilities.myfunc import error_logger

module_logger = logging.getLogger(__name__)


class ASCIIOpener(Opener):
    """
    Opener for '.dat'

    Preferred layout::

        0 timedelay1 timedelay2 ... timedelayN
        wavelength1 X11 X12 ... X1N
        wavelength2 X21 X22 ... X2N

    Legacy files with wavelengths in the first row, timedelays in the first
    column, and a transposed body are also accepted.
    """

    ALLOWED_FILES_TYPES = [".dat", ".raw"]

    _axis_looks_like_wavelength = staticmethod(axis_looks_like_wavelength)
    _max_table_bytes = 16 * 1024 * 1024

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._last_table = None

    @staticmethod
    def _revision(path):
        status = path.stat()
        return (
            path.absolute(),
            status.st_dev,
            status.st_ino,
            status.st_size,
            status.st_mtime_ns,
        )

    def table(self, path: Path, *, strict=False):
        """One immutable snapshot per opener, shared by axes and pixels."""
        key = self._revision(path)
        cached = self._last_table
        if cached is not None and cached[0] == key:
            table = cached[1]
            if strict and table.skipped_header:
                raise ValueError(f"Could not parse OD DAT file '{path}'")
            return table
        table = read_dat_table(path, allow_header=not strict)
        if self._revision(path) != key:
            raise ValueError(f"DAT file changed while reading '{path}'")
        size = (
            table.data.base.nbytes + table.wavelengths.nbytes + table.timedelays.nbytes
        )
        for array in (table.data.base, table.data, table.wavelengths, table.timedelays):
            array.setflags(write=False)
        self._last_table = (key, table) if size <= self._max_table_bytes else None
        return table

    @classmethod
    def _read_dat(cls, file_path: Path):
        table = read_dat_table(file_path, allow_header=True)
        return table.wavelengths, table.timedelays, table.data

    @staticmethod
    def _info(path, table):
        return CriticalInfo(
            path,
            number_maps=1,
            timedelays_length=len(table.timedelays),
            wavelengths_length=len(table.wavelengths),
            timedelays=table.timedelays.copy(),
            wavelengths=table.wavelengths.copy(),
            scaling_yunit="??",
        )

    def preview_map(self, file_path: Path):
        """Provide matching axes and read-only pixels without a full-frame copy."""
        table = self.table(file_path)
        return self._info(file_path, table), table.data

    def read_critical_info(self, file_path: Path) -> CriticalInfo:
        if file_path.suffix != ".dat":
            raise ValueError(
                f"Do not know how to handle {file_path.suffix} data file type."
            )
        try:
            return self._info(file_path, self.table(file_path))
        except ValueError as exc:
            error_logger(self, self.read_critical_info, exc)
            raise

    def read_map(
        self, file_path: Path, map_index=0
    ) -> Union[Measurement, Tuple[bool, str]]:
        if file_path.suffix != ".dat":
            return self.fill_critical_info(file_path)
        try:
            table = self.table(file_path)
        except (ValueError, OSError) as exc:
            return False, str(exc)
        self.add_critical_info(self._info(file_path, table))
        # Desktop tools can edit maps without modifying the cached source.
        return Measurement(
            type=file_path.suffix,
            comments="",
            author="",
            timestamp=file_path.stat().st_mtime,
            data=table.data.copy(),
            wavelengths=table.wavelengths.copy(),
            timedelays=table.timedelays.copy(),
            time_scale="??",
        ), ""

    def give_all_maps(self, file_path) -> Union[Measurement, Tuple[bool, str]]:
        measurement, comments = self.read_map(file_path, 0)
        if measurement is False:
            return False, comments
        yield measurement

    def average_map(self, file_path: Path, call_back_func=None):
        measurement, comments = self.read_map(file_path, 0)
        if measurement is False:
            raise ValueError(comments)
        if call_back_func:
            call_back_func(1, 1)
        return measurement.data
