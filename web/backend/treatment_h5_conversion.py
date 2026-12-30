"""Canonical HDF5 conversion for treatment inputs."""

import json
import os
import tempfile
from contextlib import ExitStack, closing, contextmanager, nullcontext
from pathlib import Path
from typing import Dict

import numpy as np
from treatment_detector_h5 import (
    copy_legacy_maps,
    copy_verified_maps,
    create_raw_dataset,
    write_float_map,
)

try:
    import h5py
except ImportError:  # pragma: no cover - optional runtime dependency
    h5py = None
else:
    if not hasattr(h5py, "File"):  # pragma: no cover - broken namespace install
        h5py = None


def _file_revision(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


@contextmanager
def _h5_output(target, *, guard_source=None, source_revision=None):
    """Publish a complete file only after HDF5 has flushed and closed it."""
    if guard_source is not None:
        revision = source_revision if source_revision is not None else _file_revision(guard_source)
    with tempfile.NamedTemporaryFile(
        dir=target.parent, prefix=".treatment-", suffix=".h5.tmp", delete=False
    ) as pending:
        staged = Path(pending.name)
    try:
        with h5py.File(staged, "w") as handle:
            yield handle
        if guard_source is not None and _file_revision(guard_source) != revision:
            raise ValueError("The source H5 changed while the result was being saved")
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def _preserve_h5_context(source, target, *, skip_root=()):
    with h5py.File(source, "r") as original:
        _copy_h5_context(original, target, skip_root=skip_root)


def _copy_h5_context(original, target, *, skip_root=()):
    """Keep capture metadata and auxiliary datasets beside the rewritten maps."""
    def attributes(original, output, preserve=()):
        for name in original.attrs:
            if name not in output.attrs or name in preserve:
                output.attrs[name] = original.attrs[name]

    def extra_items(original, output, skip=()):
        for name in original:
            if name in skip or name in output:
                continue
            link = original.get(name, getlink=True)
            if isinstance(link, h5py.HardLink):
                # HDF5 copies the stored data, including compressed scope traces,
                # without building a second image or waveform cube in Python.
                original.copy(name, output)
            else:
                output[name] = link

    attributes(original, target)
    extra_items(original, target, skip_root)
    for key in ("raw_data", "wavelengths", "timedelays", "map_selection/included"):
        if key in original:
            attributes(original[key], target[key])
    for key in ("metadata", "map_selection"):
        if key in original:
            preserve = (
                ("description", "source_file", "original_measurements")
                if key == "metadata"
                else ()
            )
            attributes(original[key], target[key], preserve)
            extra_items(original[key], target[key])


def _summary(source, target, count):
    return {
        "source_path": str(source),
        "output_path": str(target),
        "original_measurements": int(count),
        "compression": "gzip",
        "compression_level": 4,
    }


def _conversion_metadata(output, source, info, count, uncleaned):
    description = getattr(info, "header", "") or ""
    time_scale = str(getattr(info, "scaling_yunit", "") or "")
    output.create_group("metadata").attrs.update(
        description=str(description).replace("\0", "").encode("utf-8"),
        source_file=str(source),
        original_measurements=int(count),
        converted_without_cleaning=uncleaned,
        h5_schema_version=2,
        compression="gzip",
        compression_level=4,
        time_scale=time_scale,
        scaling_yunit=time_scale,
    )


def _selection_fields(group):
    attrs = group.attrs
    records = attrs.get("records_json", "[]")
    if isinstance(records, bytes):
        records = records.decode("utf-8", errors="ignore")
    try:
        records = json.loads(str(records))
    except (TypeError, ValueError):
        records = []
    return {
        "records": records,
        "method": str(attrs.get("method", "all")),
        "angle_threshold": attrs.get("sam_angle_threshold"),
        "surface_threshold": attrs.get("sam_surface_threshold"),
    }


class TreatmentH5Conversion:
    def _convert_detector_h5(self, source, target, progress):
        # Pin the revision before opening. Windows also needs the reader
        # closed before an in-place publication can replace the source.
        revision = _file_revision(source)
        opener = self._get_opener(source)
        with ExitStack() as publication, h5py.File(source, "r") as original:
            info = opener.critical_info_from_handle(original, source)
            count = info.number_maps
            selected = "map_selection/included" in original
            if selected and original["map_selection/included"].shape != (count,):
                raise ValueError("H5 map_selection/included does not match raw_data")
            if selected and source.resolve() == target.resolve():
                return _summary(source, target, count)
            if not count:
                raise ValueError("No measurements were found in the selected file")
            shape = (len(info.wavelengths), len(info.timedelays))
            if original["raw_data"].shape[1:] not in (shape, shape[::-1]):
                raise ValueError("Detector dimensions do not match H5 axes")

            target.parent.mkdir(parents=True, exist_ok=True)
            output = publication.enter_context(
                _h5_output(target, guard_source=source, source_revision=revision)
            )
            if "raw_sha256" in original:
                copy_verified_maps(original, output, count, progress=progress)
            else:
                copy_legacy_maps(original, output, info, progress)
            if selected:
                self._write_map_selection(
                    output,
                    opener._selection_mask(original, count),
                    **_selection_fields(original["map_selection"]),
                )
            else:
                self._write_map_selection(output, np.ones(count, dtype=bool))
            _conversion_metadata(output, source, info, count, not selected)
            _copy_h5_context(original, output)
        return _summary(source, target, count)

    def convert_file_to_h5(self, source_path: Path, output_path: Path, progress_callback=None) -> Dict[str, object]:
        if h5py is None:
            raise ValueError("h5py is not available in this Python environment")

        source = Path(source_path).expanduser()
        if not source.is_file():
            raise ValueError("Selected file does not exist")
        target = Path(output_path).expanduser()

        if source.suffix.lower() == ".h5":
            return self._convert_detector_h5(source, target, progress_callback)

        if source.suffix.lower() == ".dat":
            # Borrow the immutable table even when it exceeds the reader's cache.
            revision = _file_revision(source)
            info, plane = self._get_opener(source).preview_map(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            with _h5_output(target, guard_source=source, source_revision=revision) as output:
                output["timedelays"] = info.timedelays
                output["wavelengths"] = info.wavelengths
                data = create_raw_dataset(output, 1, plane.shape)
                # The H5 reader treats square detector storage as time-first.
                write_float_map(data, 0, plane.T if plane.shape[0] == plane.shape[1] else plane)
                if progress_callback:
                    progress_callback(1, 1)
                self._write_map_selection(output, np.ones(1, dtype=bool))
                _conversion_metadata(output, source, info, 1, True)
            return _summary(source, target, 1)

        opener, info = self._get_opener_and_info(source)
        if not hasattr(opener, "give_all_maps"):
            raise ValueError("Selected file type does not support H5 conversion")

        if all(
            hasattr(info, attr)
            for attr in (
                "bytes_per_point",
                "data_pos",
                "timedelays_length",
                "wavelengths_length",
                "number_maps",
            )
        ):
            return self._convert_hamamatsu_file_to_h5(source, output_path, info, progress_callback)

        measurements = iter(opener.give_all_maps(source))
        target.parent.mkdir(parents=True, exist_ok=True)
        reader = (
            closing(measurements)
            if hasattr(measurements, "close")
            else nullcontext(measurements)
        )
        with _h5_output(target) as h5_file, reader:
            first_measurement = next(measurements, None)
            if first_measurement is None:
                raise ValueError("No measurements were found in the selected file")

            first_map = np.asarray(first_measurement.data)
            expected_measurements = int(getattr(info, "number_maps", 0) or 0) or 1

            h5_file.create_dataset("timedelays", data=np.asarray(info.timedelays, dtype=float))
            h5_file.create_dataset("wavelengths", data=np.asarray(info.wavelengths, dtype=float))
            raw_dataset = create_raw_dataset(h5_file, expected_measurements, first_map.shape)
            write_float_map(raw_dataset, 0, first_map)
            del first_map, first_measurement
            if progress_callback:
                progress_callback(1, expected_measurements)
            written_measurements = 1
            for index, measurement in enumerate(measurements, start=1):
                if index >= expected_measurements:
                    raise ValueError(
                        f"Expected {expected_measurements} maps, read more"
                    )
                write_float_map(raw_dataset, index, np.asarray(measurement.data))
                del measurement
                written_measurements = index + 1
                if progress_callback:
                    progress_callback(written_measurements, expected_measurements)
            if written_measurements != expected_measurements:
                raise ValueError(
                    f"Expected {expected_measurements} maps, "
                    f"read {written_measurements}"
                )

            self._write_map_selection(h5_file, np.ones(written_measurements, dtype=bool))
            _conversion_metadata(h5_file, source, info, written_measurements, True)
        return _summary(source, target, written_measurements)

    def _convert_hamamatsu_file_to_h5(self, source: Path, output_path: Path, info, progress_callback=None) -> Dict[str, object]:
        number_type_by_size = {
            1: np.int8,
            2: "<i2",
            4: "<i4",
        }
        number_type = number_type_by_size.get(int(info.bytes_per_point))
        if number_type is None:
            raise ValueError(f"Unsupported Hamamatsu bytes_per_point: {info.bytes_per_point}")

        number_maps = int(info.number_maps or 1)
        timedelays_length = int(info.timedelays_length)
        wavelengths_length = int(info.wavelengths_length)
        size_data_bytes = int(info.bytes_per_point) * timedelays_length * wavelengths_length
        target = Path(output_path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)

        with _h5_output(target) as h5_file:
            h5_file.create_dataset("timedelays", data=np.asarray(info.timedelays, dtype=float))
            h5_file.create_dataset("wavelengths", data=np.asarray(info.wavelengths, dtype=float))
            raw_dataset = h5_file.create_dataset(
                "raw_data",
                shape=(number_maps, wavelengths_length, timedelays_length),
                chunks=(1, min(wavelengths_length, 128), min(timedelays_length, 128)),
                dtype=float,
                shuffle=True,
                compression="gzip",
                compression_opts=4,
            )
            with open(source, "rb") as file_handle:
                # Reject implausible header dimensions before allocating the frame.
                if int(info.data_pos) + size_data_bytes > os.fstat(file_handle.fileno()).st_size:
                    raise ValueError(f"Could not read full HIS map 1/{number_maps} from {source}")
                frame = np.empty((timedelays_length, wavelengths_length), dtype=number_type)
                for map_index in range(number_maps):
                    offset = int(info.data_pos) + 64 * map_index + map_index * size_data_bytes
                    file_handle.seek(offset, 0)
                    if file_handle.readinto(frame) != size_data_bytes:
                        raise ValueError(
                            f"Could not read full HIS map {map_index + 1}/{number_maps} from {source}"
                        )
                    raw_dataset[map_index] = frame.T
                    if progress_callback:
                        progress_callback(map_index + 1, number_maps)

            self._write_map_selection(
                h5_file,
                np.ones(number_maps, dtype=bool),
            )

            _conversion_metadata(h5_file, source, info, number_maps, True)
        return _summary(source, target, number_maps)
