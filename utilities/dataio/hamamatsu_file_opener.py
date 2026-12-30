"""
Created on 17 avr. 2015
"Read the Hamamatsu header,DATA, Time Delays and Wavelenghs for the given __filepath

@author: saldenisov
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple, Union

import numpy as np

from utilities.dataio.opener import CriticalInfo, Opener
from utilities.datastructures.mes_independent.measurments_dataclass import (
    Hamamatsu,
    Measurement,
)
from utilities.errors.myexceptions import NoSuchFileType


@dataclass
class CriticalInfoHamamatsu(CriticalInfo):
    bytes_per_point: int
    data_pos: int
    file_type: str
    header: str
    scaling_xscale: np.double
    scaling_xunit: str
    scaling_yscale: np.double
    y_offset: int


def _revision(path):
    stat = path.stat()
    return (path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


class HamamatsuFileOpener(Opener):
    """
    Opener for '.img' and '.his' formats used by Hamamatsu STREAK-cameras,

    """

    ALLOWED_FILES_TYPES = ['.his', '.img']

    MAX_MEAN_BYTES = 8 * 1024 * 1024

    def __init__(self, **kwargs):
        super().__init__()
        self._mean = None
        self._header = None

    def average_map(self, file_path: Path, call_back_func=None):
        revision = _revision(file_path)
        info = self.read_critical_info(file_path)
        cached = self._mean
        if cached is not None and cached[0] == revision and call_back_func is None:
            return cached[1].copy()
        self._mean = None
        del cached
        data = np.zeros((info.wavelengths_length, info.timedelays_length))
        count = 0
        for frame in self.give_all_maps(file_path):
            if isinstance(frame, bool):
                raise ValueError("Incomplete Hamamatsu frame")
            data += frame.data
            count += 1
            if call_back_func:
                call_back_func(count, info.number_maps)
        if count != info.number_maps or _revision(file_path) != revision:
            raise ValueError("HIS changed during averaging")
        data /= count
        data += 1  # Preserve the historical Hamamatsu average offset.
        if data.nbytes <= self.MAX_MEAN_BYTES:
            self._mean = revision, data.copy()
        return data

    def read_critical_info(self, file_path: Path) -> CriticalInfoHamamatsu:
        if file_path.suffix.lower() not in self.ALLOWED_FILES_TYPES:
            raise NoSuchFileType(file_path.suffix)
        revision = _revision(file_path)
        cached = self._header
        if cached is not None and cached[0] == revision:
            return cached[1]
        info = self._read_header(file_path)
        if _revision(file_path) != revision:
            raise ValueError("HIS changed while reading its header")
        self._header = revision, info
        return info

    def _read_header(self, file_path: Path) -> CriticalInfoHamamatsu:
        pos = 0
        with open(file_path, 'rb') as file:
            head_64_bytes = bytearray(file.read(64))
            pos += 64
            comments_length = int.from_bytes(head_64_bytes[2:4], byteorder='little')
            # TODO: need to find where ends real header with text
            # TODO: need to understand what are the comments, how do they relate to datastructures
            header = file.read(comments_length)#.decode(encoding='utf-8')
            header = header.decode(encoding='UTF-8', errors='ignore')
            pos += comments_length
        file_type = self.get_img_type(header)
        # Set scales parameters
        scaling_xscale, scaling_xunit, scaling_yscale, scaling_yunit = self.set_scales_param(header)

        wavelengths_length = int.from_bytes(head_64_bytes[4:6], byteorder='little')
        timedelays_length = int.from_bytes(head_64_bytes[6:8], byteorder='little')
        y_offset = int.from_bytes(head_64_bytes[10:12], byteorder='little')
        # Bytes for 1 pixel
        pixel_size = int.from_bytes(head_64_bytes[12:14], byteorder='little')
        if pixel_size == 3:
            bytes_per_point = 4
        elif pixel_size == 2:
            bytes_per_point = 2
        elif pixel_size == 1:
            bytes_per_point = 1
        else:
            bytes_per_point = 1

        number_maps = int.from_bytes(head_64_bytes[14:16], byteorder='little')
        if number_maps == 0:
            number_maps = 1

        timedelays = self.get_timedelays_stat(filepath=file_path, header=header,
                                              timedelays_length=timedelays_length,
                                              scaling_yunit=scaling_yunit, scaling_yscale=scaling_yscale)

        wavelengths = self.get_wavelengths_stat(filepath=file_path, header=header, file_type=file_type,
                                                wavelengths_length=wavelengths_length)

        return CriticalInfoHamamatsu(bytes_per_point=bytes_per_point, data_pos=pos, file_path=file_path,
                                     file_type=file_type, number_maps=number_maps, header=header,
                                     scaling_xscale=scaling_xscale, scaling_xunit=scaling_xunit,
                                     scaling_yscale=scaling_yscale, scaling_yunit=scaling_yunit,
                                     y_offset=y_offset, timedelays_length=timedelays_length,
                                     wavelengths_length=wavelengths_length, timedelays=timedelays,
                                     wavelengths=wavelengths)

    @staticmethod
    def _frame(stream, info, index, stat):
        """Decode one signed ITEX image into independent writable storage."""
        size = info.bytes_per_point * info.timedelays_length * info.wavelengths_length
        offset = info.data_pos + (64 + size) * index
        if offset + size > stat.st_size:
            raise ValueError(f"Truncated HIS frame {index + 1}")
        stream.seek(offset)
        data = np.empty(
            (info.timedelays_length, info.wavelengths_length),
            dtype=f"<i{info.bytes_per_point}",
        )
        if stream.readinto(data) != size:
            raise ValueError(f"Truncated HIS frame {index + 1}")
        return Hamamatsu(
            type=info.file_path.suffix, comments=info.header, author="",
            timestamp=stat.st_mtime, data=data.T, wavelengths=info.wavelengths,
            timedelays=info.timedelays, time_scale=info.scaling_yunit,
        )

    def read_map(self, file_path: Path, map_index=0) -> Union[Tuple[Hamamatsu, str], Tuple[bool, str]]:
        ok, comments = self.fill_critical_info(file_path)
        if not ok:
            return False, comments
        info = self.paths[file_path]
        index = max(0, min(map_index, info.number_maps - 1))
        with open(file_path, "rb") as stream:
            try:
                return self._frame(stream, info, index, os.fstat(stream.fileno())), ""
            except ValueError as exc:
                return False, str(exc)

    def get_timedelays_stat(self, filepath: Path, header: str,
                            timedelays_length,
                            scaling_yunit, scaling_yscale) -> np.array:
        # HPD-TA can embed a calibrated Y axis while X contains detector pixels.
        marker = re.search(r'ScalingYScalingFile="#([^"\r\n]*)', header)
        if marker is not None:
            reference = re.fullmatch(r'(\d+)(?:,(\d+))?', marker.group(1))
            if reference is None:
                raise ValueError("Invalid Hamamatsu time calibration reference")
            offset, count = reference.groups()
            if int(offset) < 64 or (count is not None and int(count) != timedelays_length):
                raise ValueError("Hamamatsu time calibration does not match image height")
            with filepath.open('rb') as file:
                file.seek(int(offset))
                table = file.read(timedelays_length * 4)
            if len(table) != timedelays_length * 4:
                raise ValueError("Truncated Hamamatsu time calibration table")
            timedelays = np.frombuffer(table, dtype='<f4')
            if not np.isfinite(timedelays).all():
                raise ValueError("Hamamatsu time calibration contains nonfinite values")
            return timedelays

        divider = 1000 if scaling_yunit == 'ps' else 1
        return [i * scaling_yscale / divider for i in range(timedelays_length)]

    def get_wavelengths_stat(self, filepath: Path, header: str, file_type,
                             wavelengths_length) -> np.array:
        if file_type == 'Normal':
            from_ = int(header.split("ScalingXScalingFile=")[1][2:].split(",")[0])
            with open(filepath, 'rb') as file:
                file.seek(from_, 0)
                wavelengts_bytes = bytearray(file.read(wavelengths_length * 4))

            wavelengths = np.frombuffer(wavelengts_bytes, dtype="<f4")
        else:
            wavelengths = np.arange(wavelengths_length)

        return wavelengths

    def get_img_type(self, header) -> str:
        try:
            xscaling_file = header.split("ScalingXScalingFile=")[1][1:6]
            if xscaling_file != 'Other':
                return 'Normal'
            else:
                return 'Other'
        except Exception as e:
            self.logger.error(f'get_image_type func: {e}')
            return 'Normal'

    def _stream(self, file_path, *, paired):
        revision = _revision(file_path)
        ok, comments = self.fill_critical_info(file_path)
        if not ok:
            raise ValueError(comments)
        info = self.paths[file_path]
        with open(file_path, "rb") as stream:
            stat = os.fstat(stream.fileno())
            if (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns) != revision[1:5]:
                raise ValueError("HIS changed before reading frames")
            for index in range(0, info.number_maps, 2 if paired else 1):
                first = self._frame(stream, info, index, stat)
                if paired:
                    # Historical odd-length sequences clamp the final index.
                    second = min(index + 1, info.number_maps - 1)
                    yield first, self._frame(stream, info, second, stat)
                else:
                    yield first
                del first
        if _revision(file_path) != revision:
            raise ValueError("HIS changed while reading frames")

    def give_all_maps(self, file_path) -> Union[Measurement, Tuple[bool, str]]:
        yield from self._stream(file_path, paired=False)

    def give_pair_maps(self, filepath) -> Union[Tuple[Measurement], Tuple[bool, str]]:
        yield from self._stream(filepath, paired=True)

    def set_scales_param(self, header: str):
        scalingxscale = np.double(header.split("ScalingXScale=")[1].split(",")[0])
        scalingxunit = header.split("ScalingXUnit=")[1][1:].split(",")[0][:-1]

        if scalingxunit == "No unit":
            scalingxunit = 'pixel'

        scalingyscale = np.double(header.split("ScalingYScale=")[1].split(",")[0])
        scalingyunit = header.split("ScalingYUnit=")[1][1:3]

        return scalingxscale, scalingxunit, scalingyscale, scalingyunit
