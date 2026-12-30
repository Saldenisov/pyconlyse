"""
Created on 05 june 2024

@author: saldenisov
"""

# import logging
import logging
import re
from pathlib import Path
from typing import Iterator, Tuple, Union

import h5py
import numpy as np

from utilities.dataio.map_mean import MapMean
from utilities.dataio.opener import CriticalInfo, Opener
from utilities.datastructures.mes_independent.measurments_dataclass import Measurement
from utilities.errors.myexceptions import NoSuchFileType

module_logger = logging.getLogger(__name__)


class H5Opener(Opener):
    ALLOWED_FILES_TYPES = ['.h5']
    TIME_UNIT_RE = re.compile(r"(?<![A-Za-z])(?:\d+(?:\.\d+)?)\s*(fs|ps|ns|us|µs|ms|s)(?![A-Za-z])", re.IGNORECASE)

    @staticmethod
    def _data_key(h5_file) -> str:
        return "raw_data"

    @staticmethod
    def _kept_indices(h5_file):
        if "metadata" not in h5_file:
            return None
        if "kept_indices" not in h5_file["metadata"].attrs:
            return None
        return np.asarray(h5_file["metadata"].attrs["kept_indices"], dtype=int)

    @staticmethod
    def _selection_mask(h5_file, raw_map_count: int) -> np.ndarray:
        """Return the active-map mask for canonical H5 treatment files.

        Files written before the non-destructive cleaning schema have no
        ``map_selection`` group.  They therefore retain their historical
        behaviour: every map physically present in ``raw_data`` is active.
        """
        if "map_selection" not in h5_file:
            return np.ones(raw_map_count, dtype=bool)
        selection_group = h5_file["map_selection"]
        if "included" not in selection_group:
            return np.ones(raw_map_count, dtype=bool)
        included = np.asarray(selection_group["included"], dtype=bool)
        if included.shape != (raw_map_count,):
            module_logger.warning(
                "H5Opener: ignoring malformed map_selection/included with shape %s",
                included.shape,
            )
            return np.ones(raw_map_count, dtype=bool)
        return included

    @staticmethod
    def _original_measurements(h5_file):
        if "metadata" not in h5_file:
            return None
        if "original_measurements" not in h5_file["metadata"].attrs:
            return None
        return int(h5_file["metadata"].attrs["original_measurements"])

    @staticmethod
    def _as_text(value) -> str:
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="ignore")
        if hasattr(value, "item"):
            try:
                return H5Opener._as_text(value.item())
            except Exception:
                pass
        return str(value or "")

    @classmethod
    def _time_unit_from_path(cls, file_path: Path) -> str:
        normalized = str(file_path).replace("\\", "/")
        match = cls.TIME_UNIT_RE.search(normalized)
        if not match:
            return ""
        unit = match.group(1).replace("µ", "u").lower()
        return unit

    @classmethod
    def _time_unit_from_metadata(cls, h5_file, file_path: Path) -> str:
        comments = ""
        if "metadata" in h5_file:
            md = h5_file["metadata"]
            for attr_name in ("time_scale", "scaling_yunit", "scaling_yunit_original"):
                if attr_name in md.attrs:
                    value = cls._as_text(md.attrs[attr_name]).strip()
                    if value and value != "??":
                        return value
            if "description" in md.attrs:
                comments = cls._as_text(md.attrs["description"])

        if "ScalingYUnit=" in comments:
            try:
                return comments.split("ScalingYUnit=")[1][1:].split(",")[0].strip().strip('"')[:3]
            except Exception:
                pass

        return cls._time_unit_from_path(file_path) or "??"

    def read_critical_info(self, file_path: Path) -> CriticalInfo:
        """Read axes and basic info from an HDF5 file.

        We are robust to older files that may miss the ``metadata`` group or the
        ``ScalingYUnit=`` tag in the description. In that case we fall back to a
        dummy scaling unit.
        """
        if file_path.suffix not in self.ALLOWED_FILES_TYPES:
            raise NoSuchFileType(file_path.suffix)
        with h5py.File(file_path, "r") as handle:
            return self.critical_info_from_handle(handle, file_path)

    def critical_info_from_handle(self, handle, file_path: Path) -> CriticalInfo:
        """Read axes from the same open H5 revision as the detector pixels."""
        timedelays = np.array(handle["timedelays"])
        wavelengths = np.array(handle["wavelengths"])
        return CriticalInfo(
            file_path=file_path,
            timedelays_length=len(timedelays),
            wavelengths_length=len(wavelengths),
            timedelays=timedelays,
            wavelengths=wavelengths,
            number_maps=handle[self._data_key(handle)].shape[0],
            scaling_yunit=self._time_unit_from_metadata(handle, file_path),
        )

    @staticmethod
    def _time_first(shape, info):
        return shape == (len(info.timedelays), len(info.wavelengths))

    def detector_data(self, handle, info):
        """Check axes before a singleton dimension can broadcast into a full OD map."""
        raw = handle[self._data_key(handle)]
        if raw.ndim != 3:
            raise ValueError("Expected 2D H5 detector maps")
        shape = (len(info.wavelengths), len(info.timedelays))
        if not all(shape) or raw.shape[1:] not in (shape, shape[::-1]):
            raise ValueError(
                f"H5 detector shape {raw.shape[1:]} does not match axes {shape} "
                "in either orientation"
            )
        return raw

    def inspect_maps(self, handle, file_path: Path):
        """Report the reader's output layout without decoding a detector frame."""
        info = self.critical_info_from_handle(handle, file_path)
        if not info.number_maps:
            raise ValueError("Could not read first map from file")
        shape = handle[self._data_key(handle)].shape[1:]
        if self._time_first(shape, info):
            shape = shape[::-1]
        return info, shape, self._original_measurements(handle)

    def _reorient_data2d(self, data: np.ndarray, info: CriticalInfo) -> np.ndarray:
        """Return data with shape (wavelengths, timedelays) based on axis lengths.

        Some H5 files store raw_data as (timedelays, wavelengths), others as
        (wavelengths, timedelays). We detect which is which by comparing the
        2D shape to (len(timedelays), len(wavelengths)) and
        (len(wavelengths), len(timedelays)). If ``data`` is not 2D, we leave it
        untouched and just log, since such files are outside the scope of this
        Treatment GUI.
        """
        if data.ndim != 2:
            module_logger.error(
                "H5Opener: expected 2D data slice but got shape %s; leaving as-is",
                data.shape,
            )
            return data

        nt, nw = data.shape
        expected_t = len(info.timedelays)
        expected_w = len(info.wavelengths)

        if self._time_first(data.shape, info):
            # Stored as (timedelays, wavelengths) → transpose.
            return data.T
        if (nt, nw) == (expected_w, expected_t):
            # Already (wavelengths, timedelays).
            return data

        # Unexpected shape: log and return as-is so caller can decide what to do.
        module_logger.error(
            "H5Opener: unexpected raw_data 2D shape %s for file %s; "
            "expected (%d, %d) or (%d, %d)",
            data.shape,
            info.file_path,
            expected_t,
            expected_w,
            expected_w,
            expected_t,
        )
        return data

    def _map_reader(self, handle, file_path, *, text_comments=False):
        """Read metadata once per open file. Each returned map owns its pixels."""
        info = self.paths[file_path]
        raw = handle[self._data_key(handle)]
        kept = self._kept_indices(handle)
        original = self._original_measurements(handle)
        selected = "map_selection" in handle and "included" in handle["map_selection"]
        comments = (
            handle["metadata"].attrs.get("description", "")
            if "metadata" in handle
            else ""
        )
        if text_comments:
            comments = self._as_text(comments)
        timestamp = file_path.stat().st_mtime

        def read(index):
            measurement = Measurement(
                type=file_path.suffix,
                comments=comments,
                author="",
                timestamp=timestamp,
                data=self._reorient_data2d(raw[index], info),
                wavelengths=info.wavelengths,
                timedelays=info.timedelays,
                time_scale=info.scaling_yunit,
            )
            if kept is not None and not selected and index < len(kept):
                measurement.original_index = int(kept[index])
            else:
                measurement.original_index = int(index)
            if original is not None:
                measurement.original_measurements = original
            return measurement

        return read

    def read_map(
        self, file_path: Path, map_index=0
    ) -> Tuple[Union[Measurement, bool], str]:
        """Return one wavelength-by-time map, regardless of its selection state."""
        if file_path not in self.paths:
            success, comments = self.fill_critical_info(file_path)
            if not success:
                return False, comments
        with h5py.File(file_path, "r") as handle:
            read = self._map_reader(handle, file_path, text_comments=True)
            return read(map_index), ""

    def _active_indices(self, handle, count, include_excluded):
        if include_excluded or "map_selection" not in handle:
            return range(count)
        return np.flatnonzero(self._selection_mask(handle, count))

    def average_map(
        self, file_path: Path, call_back_func=None, include_excluded: bool = False
    ):
        """Average selected detector frames without materializing the H5 cube."""
        if file_path not in self.paths and not self.fill_critical_info(file_path)[0]:
            return False

        info = self.paths[file_path]
        with h5py.File(file_path, "r") as handle:
            return self.average_from_handle(handle, info, include_excluded)

    def average_from_handle(self, handle, info, include_excluded=False):
        """Reduce maps using the same open H5 revision as the supplied axes."""
        raw = self.detector_data(handle, info)
        original = self._original_measurements(handle)
        if include_excluded and original is not None and original > len(raw):
            raise ValueError(
                "Legacy H5 does not contain all original maps in raw_data; "
                "restore its raw-map selection before uncleaned calculation"
            )
        indices = iter(self._active_indices(handle, len(raw), include_excluded))
        first = next(indices, None)
        if first is None:
            raise ValueError("H5 map selection excludes every map")
        average = MapMean(raw[int(first)])
        for index in indices:
            average.add(raw[int(index)])
        return self._reorient_data2d(average.mean(), info)

    def give_all_maps(
        self, file_path, include_excluded: bool = False
    ) -> Iterator[Measurement]:
        """Yield active maps in raw order, or the full archive for a cleaning audit.

        The reader stays open until exhaustion or close. Skipped frames are never
        decoded. Retaining a measurement cannot retain the rest of the archive.
        """
        if file_path not in self.paths:
            success, comments = self.fill_critical_info(file_path)
            if not success:
                return success, comments
        with h5py.File(file_path, "r") as handle:
            count = len(handle[self._data_key(handle)])
            read = self._map_reader(handle, file_path)
            for index in self._active_indices(handle, count, include_excluded):
                yield read(int(index))
