"""H5 storage for SAM selection and restoration."""

import json

import numpy as np
from treatment_h5_conversion import _h5_output, _preserve_h5_context, h5py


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


def _legacy_indices(attrs, name, count):
    values = np.asarray(attrs.get(name, []))
    if values.shape != (count,) or values.dtype.kind not in "iu":
        raise ValueError(f"Invalid legacy H5 {name} indices for {count} maps")
    return [int(i) for i in values]


def _legacy_order(source):
    raw, deleted = source["raw_data"], source["deleted/data"]
    if raw.ndim != 3 or deleted.ndim != 3 or raw.shape[1:] != deleted.shape[1:]:
        raise ValueError("Inconsistent legacy H5 detector dimensions")
    attrs = source["metadata"].attrs if "metadata" in source else {}
    total = len(raw) + len(deleted)
    if int(attrs.get("original_measurements", total)) != total:
        raise ValueError(
            "Legacy H5 indices do not cover the original measurement count"
        )
    removed = _legacy_indices(source["deleted"].attrs, "indices", len(deleted))
    all_indices = set(range(total))
    if "kept_indices" in attrs:
        kept = _legacy_indices(attrs, "kept_indices", len(raw))
    else:
        # Legacy writers stored retained maps in acquisition order.
        kept = sorted(all_indices.difference(removed))
    if len(kept) != len(raw) or set(kept + removed) != all_indices:
        raise ValueError("Legacy H5 indices overlap or omit original maps")
    return kept, removed


def _raw_dataset(handle, count, shape):
    if len(shape) != 2 or not all(shape):
        raise ValueError("Expected nonempty 2D detector maps")
    height, width = shape
    # Keep chunks inside one map, so writes never recompress earlier frames.
    rows = min(height, max(1, 262144 // (8 * width)))
    return handle.create_dataset(
        "raw_data",
        shape=(count, *shape),
        dtype=np.float64,
        chunks=(1, rows, width),
        compression="gzip",
        compression_opts=4,
    )


def restore_deleted(path, write_selection):
    # The source must close before Windows can replace it.
    with _h5_output(path) as output, h5py.File(path, "r") as source:
        if "map_selection/included" in source or "deleted/data" not in source:
            raise ValueError("H5 map selection changed during restore")
        kept, removed = _legacy_order(source)
        count = len(kept) + len(removed)
        records = _records(source["deleted"])
        for axis in ("wavelengths", "timedelays"):
            output[axis] = np.asarray(source[axis], dtype=float)
        shape = source["raw_data"].shape[1:]
        data = _raw_dataset(output, count, shape)
        buffer = np.empty(shape, dtype=np.float64)
        for key, indices in (("raw_data", kept), ("deleted/data", removed)):
            maps = source[key]
            for offset, index in enumerate(indices):
                maps.read_direct(buffer, source_sel=np.s_[offset, :, :])
                data[index] = buffer
        write_selection(output, np.ones(count, dtype=bool), method="restore")
        meta = output.create_group("metadata")
        _preserve_h5_context(path, output, skip_root=("deleted",))
        meta.attrs.update(
            original_measurements=count,
            cleaned_measurements=count,
            kept_indices=np.arange(count, dtype=np.int64),
            removed_indices=np.empty(0, dtype=np.int64),
            removed_records_json="[]",
            restored_deleted_measurements=len(removed),
            restored_from_deleted=True,
            h5_schema_version=2,
        )
    return _result(path, count, len(removed), previous_deleted_records=records)
