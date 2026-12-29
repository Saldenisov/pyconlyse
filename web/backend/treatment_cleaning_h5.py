"""H5 storage for SAM selection and restoration."""

import json

import numpy as np
from treatment_h5_conversion import h5py


def _records(group):
    try:
        records = json.loads(group.attrs.get("records_json", "[]"))
    except (TypeError, ValueError):
        return []
    return records[:128] if isinstance(records, list) else []


def _result(path, count, restored=0, **extra):
    return {
        "file_path": str(path),
        "restored": bool(restored),
        "restored_measurements": restored,
        "current_measurements": count,
        "original_measurements": count,
        **extra,
    }


def _mask(handle, count):
    included = handle["map_selection/included"]
    if included.shape != (count,) or handle["raw_data"].shape[0] != count:
        raise ValueError("H5 map_selection/included does not match raw_data")
    return np.asarray(included, dtype=bool)


def _set_attrs(group, values):
    for name, value in values.items():
        if value is not None:
            group.attrs[name] = value
        elif name in group.attrs:
            del group.attrs[name]


def _reset_mask(handle, previous, restored):
    group = handle["map_selection"]
    included = group["included"]
    count = len(previous)
    meta = handle.require_group("metadata")
    changes = (
        (
            meta,
            dict(
                original_measurements=count,
                cleaned_measurements=count,
                h5_schema_version=2,
                kept_indices=np.arange(count, dtype=np.int64),
                removed_indices=np.empty(0, dtype=np.int64),
                removed_records_json="[]",
                restored_excluded_measurements=restored,
                restored_from_map_selection=True,
            ),
        ),
        (
            group,
            dict(
                schema_version=1,
                method="restore",
                records_json="[]",
                sam_angle_threshold=None,
                sam_surface_threshold=None,
            ),
        ),
    )
    # Keep the existing dataset, its compression, attributes and hard links.
    # Roll back ordinary write failures without copying any camera data.
    previous_attrs = [
        (g, {name: g.attrs.get(name) for name in values}) for g, values in changes
    ]
    included[:] = True
    try:
        for target, values in changes:
            _set_attrs(target, values)
        handle.flush()
    except Exception:
        included[:] = previous
        for target, saved in previous_attrs:
            _set_attrs(target, saved)
        raise


def restore_selection(path):
    """Return None only for legacy files containing physically removed maps."""
    with h5py.File(path, "r") as handle:
        if "raw_data" not in handle:
            raise ValueError("H5 file does not contain raw_data")
        raw = handle["raw_data"]
        if raw.ndim != 3:
            raise ValueError("Restore denoising requires map-based H5 data")
        count = len(raw)
        if "map_selection/included" not in handle:
            if "deleted/data" in handle and handle["deleted/data"].size:
                return None
            return _result(path, count)
        previous = _mask(handle, count)
        restored = count - int(np.count_nonzero(previous))
        if not restored:
            return _result(path, count)

    # Recheck after upgrading the read-only handle. A no-op needs no write access.
    with h5py.File(path, "r+") as handle:
        if not np.array_equal(_mask(handle, count), previous):
            raise ValueError("H5 map selection changed during restore")
        records = _records(handle["map_selection"])
        _reset_mask(handle, previous, restored)
    return _result(path, count, restored, previous_removed_records=records)
