"""Write a cleaned H5 while preserving its raw frame archive."""

import json
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from treatment_h5_conversion import h5py
from utilities.dataio.vd2_paired_integrity import inspect_paired_prefix, is_paired_recording


def write_cleaned_h5(
    output_path: Path,
    info,
    kept_measurements: List[object],
    removed_measurements: Optional[List[object]],
    original_file_path: Path,
    original_measurements: int,
    angle_threshold: float,
    surface_threshold: float,
    kept_indices: Optional[List[int]] = None,
    removed_indices: Optional[List[int]] = None,
    removed_records: Optional[List[Dict[str, object]]] = None,
    preserve_existing_deleted: bool = True,
) -> None:
    """Write a canonical H5 without physically removing rejected maps.

    ``raw_data`` is the complete acquisition in original map order.  The
    authoritative cleaning result is ``map_selection/included``.  The
    compatibility parameter is intentionally retained for callers from the
    legacy save flow, but old ``/deleted`` payloads are migrated instead of
    copied into newly written files.
    """
    del preserve_existing_deleted

    total = int(original_measurements)
    if total <= 0:
        raise ValueError("Cannot write H5 map selection without measurements")

    selected_indices = [int(index) for index in (kept_indices or [])]
    if len(selected_indices) != len(kept_measurements):
        selected_indices = [
            int(getattr(measurement, "original_index", index))
            for index, measurement in enumerate(kept_measurements)
        ]
    rejected_indices = [int(index) for index in (removed_indices or [])]
    rejected_measurements = list(removed_measurements or [])
    if len(rejected_indices) != len(rejected_measurements):
        rejected_indices = [
            int(getattr(measurement, "original_index", index))
            for index, measurement in enumerate(rejected_measurements)
        ]

    indexed_maps: Dict[int, np.ndarray] = {}
    for index, measurement in zip(selected_indices, kept_measurements):
        indexed_maps[int(index)] = np.asarray(measurement.data, dtype=float)
    for index, measurement in zip(rejected_indices, rejected_measurements):
        if int(index) in indexed_maps:
            raise ValueError(f"Map {index} is both selected and excluded")
        indexed_maps[int(index)] = np.asarray(measurement.data, dtype=float)

    expected_indices = set(range(total))
    if set(indexed_maps) != expected_indices:
        raise ValueError(
            "SAM cleaning did not retain a complete map archive; refusing to write a lossy H5"
        )

    raw_data = np.asarray([indexed_maps[index] for index in range(total)], dtype=float)
    included = np.zeros(total, dtype=bool)
    included[np.asarray(selected_indices, dtype=int)] = True
    kept_indices_array = np.flatnonzero(included).astype(np.int64)
    removed_indices_array = np.flatnonzero(~included).astype(np.int64)
    paired_metadata = {}
    paired_attrs = {}
    if original_file_path.suffix.lower() == ".h5" and original_file_path.is_file():
        with h5py.File(original_file_path, "r") as original:
            if "beam_on" in original:
                paired_metadata = {key: np.asarray(original[key]) for key in (
                    "beam_on", "camera_sequence", "camera_timestamp_ms", "background",
                ) if key in original}
            if is_paired_recording(original) and "raw_data" in original:
                prefix = inspect_paired_prefix(original)
                metadata = original.get("metadata")
                if metadata is not None:
                    paired_attrs = {key: metadata.attrs[key] for key in (
                        "phase", "status", "frame_count", "pair_count", "configuration",
                        "machine_before", "spectral_reference",
                    ) if key in metadata.attrs}
                if (prefix.problem or paired_attrs.get("status") in ("recording", "failed")) and (
                    original_file_path.resolve() == output_path.resolve()
                ):
                    raise ValueError("Save interrupted paired H5 cleaning to a separate file")

    with h5py.File(output_path, "w") as h5_file:
        metadata_group = h5_file.create_group("metadata")
        metadata_group.attrs.update(paired_attrs)
        for key, values in paired_metadata.items():
            h5_file.create_dataset(key, data=values)
        h5_file.create_dataset("timedelays", data=np.asarray(info.timedelays, dtype=float))
        h5_file.create_dataset("wavelengths", data=np.asarray(info.wavelengths, dtype=float))
        h5_file.create_dataset(
            "raw_data",
            data=raw_data,
            compression="gzip",
            compression_opts=4,
        )
        from treatment_service import TreatmentDataService

        TreatmentDataService._write_map_selection(
            h5_file,
            included,
            records=removed_records,
            method="sam",
            angle_threshold=angle_threshold,
            surface_threshold=surface_threshold,
        )

        description = getattr(info, "header", "") or ""
        time_scale = getattr(info, "scaling_yunit", "") or ""
        metadata_group.attrs["description"] = str(description).replace("\0", "").encode("utf-8")
        metadata_group.attrs["sam_angle_threshold"] = float(angle_threshold)
        metadata_group.attrs["sam_surface_threshold"] = float(surface_threshold)
        metadata_group.attrs["compression"] = "gzip"
        metadata_group.attrs["compression_level"] = 4
        metadata_group.attrs["time_scale"] = str(time_scale)
        metadata_group.attrs["scaling_yunit"] = str(time_scale)
        metadata_group.attrs["original_file"] = str(original_file_path)
        metadata_group.attrs["original_measurements"] = total
        metadata_group.attrs["cleaned_measurements"] = int(np.count_nonzero(included))
        metadata_group.attrs["h5_schema_version"] = 2
        metadata_group.attrs["kept_indices"] = kept_indices_array
        metadata_group.attrs["removed_indices"] = removed_indices_array
        metadata_group.attrs["removed_records_json"] = json.dumps(
            removed_records or [],
            separators=(",", ":"),
        )
