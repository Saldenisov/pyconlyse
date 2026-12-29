"""H5 storage for SAM selection and restoration."""

import json
from contextlib import nullcontext
from dataclasses import dataclass
from hashlib import sha256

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
    try:
        included[:] = True
        for target, values in changes:
            _set_attrs(target, values)
        handle.flush()
    except Exception:
        if not np.array_equal(included[:], previous):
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


def _raw_dataset(handle, count, shape, dtype=np.float64):
    if len(shape) != 2 or not all(shape):
        raise ValueError("Expected nonempty 2D detector maps")
    height, width = shape
    # Keep chunks inside one map, so writes never recompress earlier frames.
    rows = min(height, max(1, 262144 // (np.dtype(dtype).itemsize * width)))
    return handle.create_dataset(
        "raw_data",
        shape=(count, *shape),
        dtype=dtype,
        chunks=(1, rows, width),
        shuffle=True,
        compression="gzip",
        compression_opts=4,
    )


def restore_deleted(path, write_selection):
    # The source must close before Windows can replace it.
    with _h5_output(path, guard_source=path) as output, h5py.File(path, "r") as source:
        if "raw_sha256" in source:
            raise ValueError("Cannot migrate deleted maps with partial frame digests")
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


@dataclass(frozen=True)
class H5Profile:
    """The data a session needs after the source H5 handle closes."""

    original_index: int
    original_measurements: int
    trace: np.ndarray
    surface: float
    dtype: np.dtype
    fingerprint: int
    revision: tuple | None = None

    def matches(self, frame):
        # A previous in-place SAM save can promote the source to float64.
        if self.dtype != frame.dtype:
            converted = frame.astype(self.dtype)
            if not np.array_equal(converted, frame, equal_nan=True):
                return False
            frame = converted
        return _session_fingerprint(frame) == self.fingerprint


def _session_fingerprint(frame):
    # This cache never crosses process boundaries. Persisted VD2 digests
    # are checked separately against the original detector bytes.
    return hash((frame.shape, frame.tobytes()))


def _check_axes(original, info):
    for key in ("wavelengths", "timedelays"):
        if not np.array_equal(original[key][:], getattr(info, key), equal_nan=True):
            raise ValueError("H5 detector calibration changed after SAM analysis")


def _write_verified_capture(original, output, indexed_maps, info):
    """Preserve the original detector layout and bytes bound to VD2 frame hashes."""
    from utilities.dataio import H5Opener

    raw = original["raw_data"]
    count = len(indexed_maps)
    hashes = original["raw_sha256"]
    if raw.ndim != 3 or len(raw) != count or hashes.shape != (count,):
        raise ValueError("VD2 detector maps and frame hashes have different counts")
    _check_axes(original, info)
    for key in ("wavelengths", "timedelays"):
        original.copy(key, output)
    data = _raw_dataset(output, count, raw.shape[1:], dtype=raw.dtype)
    digests = hashes[:]
    opener = H5Opener()
    for i in range(count):
        frame = raw[i]
        if sha256(frame).hexdigest().encode("ascii") != digests[i]:
            raise ValueError(f"VD2 frame {i} does not match its stored digest")
        record = indexed_maps[i]
        if isinstance(record, H5Profile):
            matches = record.matches(opener._reorient_data2d(frame, info))
        else:
            matches = np.array_equal(
                opener._reorient_data2d(frame, info), record.data, equal_nan=True
            )
        if not matches:
            raise ValueError(f"VD2 frame {i} changed after SAM analysis")
        data[i] = frame
        del frame


def _write_profile_maps(original, output, indexed_maps, info):
    from utilities.dataio import H5Opener

    _check_axes(original, info)
    rows, _ = _source_rows(original)
    if len(rows) != len(indexed_maps):
        raise ValueError("H5 map count changed after SAM analysis")
    opener = H5Opener()
    for key in ("wavelengths", "timedelays"):
        output[key] = np.asarray(getattr(info, key), dtype=float)
    for i, (dataset, offset) in enumerate(rows):
        plane = opener._reorient_data2d(dataset[offset], info)
        if not indexed_maps[i].matches(plane):
            raise ValueError(f"H5 frame {i} changed after SAM analysis")
        frame = np.ascontiguousarray(plane, dtype=float)
        if not i:
            data = _raw_dataset(output, len(rows), frame.shape)
        # H5Opener interprets a square detector as time by wavelength.
        data[i] = frame.T if frame.shape[0] == frame.shape[1] else frame
        del frame, plane


def write_sam_maps(output, source, info, indexed_maps):
    """Stream ordered maps from the measurement objects already held by SAM."""
    count = len(indexed_maps)
    profiles = isinstance(indexed_maps[0], H5Profile)
    if profiles and source is None:
        raise ValueError("H5 source unavailable after SAM analysis")
    if source is not None:
        with h5py.File(source, "r") as original:
            if "raw_sha256" in original:
                _write_verified_capture(original, output, indexed_maps, info)
                return
            if profiles:
                _write_profile_maps(original, output, indexed_maps, info)
                return
            if "deleted/data" in original and original["deleted/data"].size:
                kept, removed = _legacy_order(original)
                if len(kept) + len(removed) != count:
                    raise ValueError("SAM cleaning did not retain all legacy maps")
            elif "raw_data" in original and len(original["raw_data"]) != count:
                raise ValueError("H5 map count changed after SAM analysis")

    for key in ("wavelengths", "timedelays"):
        output[key] = np.asarray(getattr(info, key), dtype=float)
    for i in range(count):
        frame = np.asarray(indexed_maps[i].data, dtype=float, order="C")
        if not i:
            data = _raw_dataset(output, count, frame.shape)
        if frame.shape != data.shape[1:]:
            raise ValueError(f"Map {i + 1} has inconsistent dimensions")
        data[i] = frame
        del frame


def _source_rows(source):
    raw = source["raw_data"]
    if raw.ndim != 3:
        raise ValueError("Cleaning preview requires map-based treatment data")
    if "deleted/data" not in source or not source["deleted/data"].size:
        return [(raw, i) for i in range(len(raw))], False
    kept, removed = _legacy_order(source)
    deleted = source["deleted/data"]
    rows = [None] * (len(kept) + len(removed))
    for dataset, indices in ((raw, kept), (deleted, removed)):
        for offset, index in enumerate(indices):
            rows[index] = (dataset, offset)
    return rows, True


def read_h5_traces(path, opener, info, *, for_sam=False, handle=None, revision=None):
    """Reduce the complete archive, including hidden maps, in original order."""
    from treatment_cleaning_math import kinetics_traces, map_surface

    with nullcontext(handle) if handle is not None else h5py.File(path, "r") as source:
        rows, includes_deleted = _source_rows(source)
        if not rows:
            raise ValueError("No measurements were found in the selected file")
        profiles = []
        for i, (dataset, offset) in enumerate(rows):
            raw = dataset[offset]
            frame = opener._reorient_data2d(raw, info)
            if not i:
                traces = np.empty((len(rows), frame.shape[1]), dtype=float)
            traces[i] = kinetics_traces([frame], context="Cleaning preview")[0]
            if for_sam:
                profiles.append(
                    H5Profile(
                        i,
                        len(rows),
                        traces[i],
                        map_surface(frame, traces[i]),
                        frame.dtype,
                        _session_fingerprint(frame),
                        revision,
                    )
                )
            del frame, raw
    return traces, includes_deleted, profiles
