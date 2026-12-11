"""Verify the committed frame prefix of a VD2 paired HDF5 recording."""

from dataclasses import dataclass
import json

import h5py
import numpy as np


@dataclass(frozen=True)
class PairedPrefix:
    frames: int
    pairs: int
    problem: str = ""


def _metadata(handle):
    group = handle.get("metadata")
    return group.attrs if group is not None else {}


def is_paired_recording(handle):
    return handle is not None and ("beam_on" in handle or _metadata(handle).get("phase") == "PAIRED")


def _count(metadata, key, default):
    value = metadata.get(key, default)
    if not isinstance(value, (int, np.integer)) or isinstance(value, bool) or value < 0:
        raise ValueError(f"Invalid paired H5 {key} marker")
    return int(value)


def _vector(handle, key, dtype_kinds):
    dataset = handle.get(key)
    if not isinstance(dataset, h5py.Dataset) or dataset.ndim != 1 or dataset.dtype.kind not in dtype_kinds:
        raise ValueError(f"Missing or invalid paired H5 {key} dataset")
    return dataset


def inspect_paired_prefix(handle, *, confirmed_frames=None):
    """Use recorded lengths, commit marker, phase and camera cadence in order.

    Pre-marker exports can have roles alone, or roles and both camera vectors.
    Recordings with the native commit marker require all four frame datasets.
    The writer can also supply its last confirmed count before finalization.
    """
    metadata = _metadata(handle)
    roles = _vector(handle, "beam_on", "iub")
    sequence = timestamps = None
    if "frame_count" in metadata or "camera_sequence" in handle or "camera_timestamp_ms" in handle:
        sequence = _vector(handle, "camera_sequence", "iu")
        timestamps = _vector(handle, "camera_timestamp_ms", "iuf")
    lengths = [len(roles)]
    if sequence is not None:
        lengths.extend((len(sequence), len(timestamps)))
    raw = handle.get("raw_data")
    if raw is None and metadata.get("frame_count") == 0 and not any(lengths):
        problem = "paired H5 declares pairs without raw frames" if metadata.get("pair_count", 0) else ""
        return PairedPrefix(0, 0, problem)
    axes = tuple(len(_vector(handle, name, "iuf")) for name in ("wavelengths", "timedelays"))
    if (not isinstance(raw, h5py.Dataset) or raw.ndim != 3 or raw.dtype.kind not in "iuf"
            or not all(axes) or raw.shape[1:] not in (axes, axes[::-1])):
        raise ValueError("Invalid paired H5 raw frame geometry or dtype")
    background = handle.get("background")
    if background is not None and (not isinstance(background, h5py.Dataset)
                                   or background.shape != axes or background.dtype.kind not in "iuf"):
        raise ValueError("Invalid paired H5 embedded Bruit geometry or dtype")
    if "frame_count" not in metadata and metadata.get("status") in ("recording", "failed"):
        raise ValueError("Interrupted paired H5 is missing its frame_count marker")

    lengths.append(len(raw))
    declared = _count(metadata, "frame_count", len(raw))
    bound = min(declared, *lengths)
    if confirmed_frames is not None:
        bound = min(bound, confirmed_frames)
    problems = []
    if any(length != bound for length in (*lengths, declared)):
        problems.append(f"paired H5 has an incomplete frame tail after {bound} of {max(declared, *lengths)} frames")
    if bound:
        labels = roles[:bound]
        config = json.loads(metadata.get("configuration", "{}"))
        if not isinstance(config, dict):
            raise ValueError("Invalid paired H5 acquisition configuration")
        first = config.get("first_map_with_electrons")
        if first is not None and type(first) is not bool:
            raise ValueError("Invalid first-frame phase in paired H5 configuration")
        first = int(labels[0]) if first is None else int(first)
        valid = np.isin(labels, (0, 1)) & (labels == np.where(np.arange(bound) % 2, 1 - first, first))
        if sequence is not None:
            stamps = sequence[:bound]
            times = timestamps[:bound].astype(float)
            valid &= (stamps >= 0) & np.isfinite(times)
            valid[1:] &= ((stamps[1:] > stamps[:-1]) & (np.diff(stamps) == 1)
                          & (np.abs(np.diff(times) - 100.) <= 5.))
        invalid = np.flatnonzero(~valid)
        if invalid.size:
            bound = int(invalid[0])
            problems.append(f"paired H5 has invalid phase or cadence at frame {bound + 1}")
    pairs = bound // 2
    if confirmed_frames is None and metadata.get("status") != "recording":
        declared_pairs = _count(metadata, "pair_count", 0 if "frame_count" in metadata else pairs)
        if declared_pairs != pairs:
            problems.append(f"paired H5 declares {declared_pairs} pairs, with {pairs} verified from frames")
            pairs = min(pairs, declared_pairs)
    return PairedPrefix(bound, pairs, "; ".join(problems))


def require_finalized_pairs(handle, *, allow_stopped=False):
    """Check normal published inputs before folder or manifest processing."""
    prefix = inspect_paired_prefix(handle)
    metadata = _metadata(handle)
    # Older manifest exports lacked this attribute and did not have a frame marker.
    status = metadata.get("status", "recording" if "frame_count" in metadata else "completed")
    if prefix.problem:
        raise ValueError(prefix.problem)
    if status != "completed" and not (allow_stopped and status == "stopped"):
        raise ValueError(f"Paired H5 is {status}; a finalized recording is required")
    if not prefix.pairs or (status == "completed" and prefix.frames % 2):
        raise ValueError("Paired H5 is incomplete: only complete ABS/BASE pairs can be published")
    return prefix
