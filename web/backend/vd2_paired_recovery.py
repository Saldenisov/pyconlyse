"""Offline VD2 recovery. A stopped copy never restarts a clock or continues a burst."""

import hashlib
import json
from pathlib import Path

import h5py
import numpy as np

from utilities.dataio.vd2_photodiode import TRACE_DATASETS, validate_waveform_timing
from utilities.dataio.vd2_spectral_od import recorded_paired_reference
from vd2_paired_analysis import DetectorROI, PairedAnalysis
from vd2_paired_storage import capture_digest
from vd2_project_manifest import artifact_file
from vd2_publication import new_artifact


CAMERA_ROWS = ("raw_data", "camera_sequence", "camera_timestamp_ms", "beam_on")
SCOPE_ROWS = (*TRACE_DATASETS, "camera_sequence")


def _prefix(source, legacy):
    meta = source["metadata"]
    if meta.attrs.get("phase") != "PAIRED" or meta.attrs.get("status") not in {"recording", "failed", "stopped"}:
        raise ValueError("Select an interrupted paired VD2 recording")
    if meta.attrs.get("stop_reason") == "recovered":
        raise ValueError("This file is already a recovery copy")
    if "committed_pairs" in meta:
        count = meta["committed_pairs"][()]
        if not isinstance(count, np.integer) or "raw_sha256" not in source:
            raise ValueError("Invalid pair checkpoint")
        n = 2 * int(count)
    elif legacy and "raw_sha256" not in source:
        # Legacy files have no transaction marker. Never guess across unequal row counts.
        total = int(meta.attrs["frame_count"])
        if any(len(source[key]) != total for key in CAMERA_ROWS):
            raise ValueError("Ambiguous legacy frame counts")
        n = total - total % 2
    else:
        raise ValueError("Missing committed_pairs. Use --legacy only for older recordings")
    if n < 2:
        raise ValueError("No complete committed pair")
    rows = CAMERA_ROWS + tuple(key for key in ("raw_sha256", "physical_beam_on") if key in source)
    for key in rows:
        dataset = source[key]
        if dataset.ndim != (3 if key == "raw_data" else 1) or len(dataset) < n:
            raise ValueError(f"Incomplete committed dataset {key}")
    if not n <= meta.attrs["frame_count"] <= n + 2 or len(source["raw_data"]) > n + 2:
        raise ValueError("Inconsistent pair checkpoint and frame counts")
    return n, rows


def _check_dark(source, parent, shape):
    attrs = source["metadata"].attrs
    if not attrs.get("bruit_artifact_id"):
        raise ValueError("Missing Bruit identity")
    expected = json.loads(attrs["bruit_artifact"])
    path = Path(artifact_file(parent.parent, {"h5": expected}))
    link = source.get("bruit", getlink=True)
    if (not isinstance(link, h5py.ExternalLink) or link.path != "/"
            or (parent / link.filename).resolve() != path):
        raise ValueError("Bruit link disagrees with the stored artifact")
    with h5py.File(path, "r") as dark:
        raw = dark["raw_data"]
        if not len(raw) or raw.shape[1:] != shape:
            raise ValueError("Bruit geometry differs from camera frames")
        total = np.zeros(shape, dtype=np.float64)
        for start in range(0, len(raw), 4):
            total += raw[start:start + 4].sum(axis=0, dtype=np.float64)
        background = total / len(raw)
    if not np.isfinite(background).all() or not np.array_equal(background, source["background"][...]):
        raise ValueError("Bruit mean differs from the saved background")
    return background


def _check_metadata(source, shape):
    meta = source["metadata"]
    if "committed_pairs" in meta and capture_digest(source) != meta.attrs.get("capture_sha256"):
        raise ValueError("Saved capture settings or calibration changed")
    config = json.loads(meta.attrs["configuration"])
    machine = json.loads(meta.attrs["machine_before"])
    if not isinstance(machine, dict) or type(config.get("first_map_with_electrons")) is not bool:
        raise ValueError("Missing camera configuration or first-frame phase")
    for key, length in zip(("wavelengths", "timedelays"), shape):
        axis = source[key][...]
        if axis.shape != (length,) or not np.isfinite(axis).all():
            raise ValueError(f"Invalid paired axis {key}")
    recorded_paired_reference(meta.attrs, shape[1], shape[0])
    for key in ("spectral_calibration_json", "time_calibration_json"):
        if key in meta:
            json.loads(meta[key][()])
        elif machine.get("spectral_profile", {}).get("h5_dataset"):
            raise ValueError(f"Missing calibration dataset {key}")
    if "voice_note" in meta:
        voice = meta["voice_note"]
        audio = voice[...].tobytes()
        if (voice.attrs["size_bytes"] != len(audio)
                or hashlib.sha256(audio).hexdigest() != voice.attrs["sha256"]):
            raise ValueError("Sample voice note does not match its saved digest")
    return config


def _check_sync(source, n, config, *, allow_unpaired_tail=False):
    sequence = source["camera_sequence"][:n]
    times = source["camera_timestamp_ms"][:n]
    roles = source["beam_on"][:n]
    first = config["first_map_with_electrons"]
    if (sequence.dtype.kind != "i" or sequence[0] < 0 or not np.all(np.diff(sequence) == 1)
            or not np.isfinite(times).all() or not np.all(np.abs(np.diff(times) - 100.) <= 5.)
            or not np.all(roles[::2] == first) or not np.all(roles[1::2] == (not first))):
        raise ValueError("Discontinuous camera sequence, timestamp or beam phase")
    mode = config.get("photodiode_mode", source["metadata"].attrs.get("photodiode_mode", "off"))
    if mode not in ("auto", "off") or "oscilloscope" in source:
        count = validate_waveform_timing(source, prefix=n, sparse=mode == "auto",
                                         allow_unpaired_tail=allow_unpaired_tail)
        group = source["oscilloscope"]
        if mode == "correct" or "profile_json" in group:
            json.loads(group["profile_json"][()])
        if not count:
            return 0
        for key in SCOPE_ROWS:
            dataset = group[key]
            if key.endswith("/adc"):
                if dataset.ndim != 2 or not dataset.shape[1] or dataset.dtype.kind not in "iu":
                    raise ValueError("Invalid WaveSurfer ADC trace")
            elif dataset.ndim != 1 or not np.isfinite(dataset[:count]).all():
                raise ValueError(f"Invalid WaveSurfer field {key}")
        return count
    return 0


def _check_frame(frame, index, hashes):
    if hashes is not None and hashlib.sha256(frame).hexdigest().encode("ascii") != hashes[index]:
        raise ValueError(f"Camera RAW digest mismatch at frame {index}")
    if not np.isfinite(frame).all():
        raise ValueError(f"Invalid camera RAW at frame {index}")


def _replay(source, n, config, background, *, target=None):
    roi = config.get("roi") if not config.get("band") else None
    if roi:
        roi = DetectorROI.from_payload(roi)
        if (roi.width, roi.height) != background.shape:
            raise ValueError("ROI and RAW geometry differ")
    analysis = PairedAnalysis(background, roi)
    raw = source["raw_data"]
    if target is not None:
        # Use the same verified bytes for the saved RAW and analysis. The
        # destination remains a private temporary file until every pair passes.
        copied = target.create_dataset("raw_data", shape=(n, *raw.shape[1:]),
                                       dtype=raw.dtype, chunks=(1, *raw.shape[1:]))
        copied.attrs.update(raw.attrs)
    hashes = source["raw_sha256"][:n] if "raw_sha256" in source else None
    for start in range(0, n, 2):
        pair = raw[start:start + 2]
        for index, frame in enumerate(pair, start):
            _check_frame(frame, index, hashes)
        if target is not None:
            copied[start:start + 2] = pair
        analysis.add(*(pair if config["first_map_with_electrons"] else pair[::-1]))
    return analysis


def _copy_rows(source, target, key, n):
    original = source[key]
    data = target.create_dataset(key, shape=(n, *original.shape[1:]), dtype=original.dtype, chunks=True)
    data.attrs.update(original.attrs)
    step = 4 if data.ndim == 3 else 64
    for start in range(0, n, step):
        end = min(start + step, n)
        data[start:end] = original[start:end]


def _write_copy(source, target, rows, analysis, summary):
    n = summary["frames_recorded"]
    for key in ("wavelengths", "timedelays", "background", "metadata"):
        source.copy(key, target)
    target["bruit"] = source.get("bruit", getlink=True)
    for key in rows:
        if key != "raw_data":
            _copy_rows(source, target, key, n)
    if "oscilloscope" in source:
        group = source["oscilloscope"]
        out = target.create_group("oscilloscope")
        out.attrs.update(group.attrs)
        for key in ("profile_json", "warmup"):
            if key in group:
                group.copy(key, out)
        if summary["waveform_frames"]:
            for key in SCOPE_ROWS:
                _copy_rows(group, out, key, summary["waveform_frames"])
    target["paired_od"] = analysis.map()
    target["valid_pair_count"] = analysis.valid_count
    target["roi_block_means_mod"] = np.asarray(analysis.block_mean, dtype=float)
    if "summary" in source["metadata"].attrs:
        target["metadata"].attrs["source_summary"] = source["metadata"].attrs["summary"]
    target["metadata"].attrs.update(status="stopped", stop_reason="recovered", frame_count=n, pair_count=n // 2,
                                    summary=json.dumps(summary, allow_nan=False))


def recover_paired(source_path, output=None, *, legacy=False):
    """Inspect by default. Publish a new sibling only after validation and replay."""
    path = Path(source_path).resolve(strict=True)
    if output is not None:
        output = Path(output).absolute()
        if output.parent.resolve() != path.parent or output.suffix.lower() != ".h5":
            raise ValueError("Use a new sibling .h5 file to preserve the Bruit link")
        if output.exists():
            raise FileExistsError(output)
    with h5py.File(path, "r") as source:
        n, rows = _prefix(source, legacy)
        shape = source["raw_data"].shape[1:]
        if not all(0 < size <= 8192 for size in shape):
            raise ValueError("Invalid detector geometry")
        config = _check_metadata(source, shape)
        traces = _check_sync(source, n, config)
        background = _check_dark(source, path.parent, shape)
        summary = dict(source_file=path.name, source_status=source["metadata"].attrs["status"],
                       frames_recorded=n, pairs_recorded=n // 2, discarded_frames=len(source["raw_data"]) - n,
                       legacy="committed_pairs" not in source["metadata"], waveforms=bool(traces), waveform_frames=traces,
                       status="stopped", stop_reason="recovered", active=False)
        if output is None:
            _replay(source, n, config, background)
        else:
            with new_artifact(output) as staged, h5py.File(staged, "w") as target:
                analysis = _replay(source, n, config, background, target=target)
                _write_copy(source, target, rows, analysis, summary)
        return summary
