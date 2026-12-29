"""On-disk paired VD2 stream and immutable dark-reference selection."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import h5py
import numpy as np

from vd2_project_manifest import MANIFEST_NAME, artifact_file, load_manifest
from vd2_instrument_metadata import write_instrument_metadata
from vd2_sample_notes import note_metadata, write_sample_notes


class BruitRequired(ValueError):
    pass


@dataclass(frozen=True)
class DarkReference:
    identity: str
    artifact: dict
    image: np.ndarray
    roi_blocks: tuple[np.ndarray, ...]
    wavelengths: np.ndarray
    timedelays: np.ndarray
    time_scale: str
    description: str


def select_dark_artifact(root, sample, reuse, *, compatible=None):
    try:
        data = load_manifest(root / MANIFEST_NAME)
    except FileNotFoundError as exc:
        raise BruitRequired("Record Bruit in this project before paired acquisition") from exc
    candidates = [
        artifact for identity, artifact in data["artifacts"].items()
        if artifact["phase"] == "BRUIT" and artifact.get("status") == "completed"
        and (reuse == "latest" or (reuse == "none" and artifact["sample"] == sample) or reuse == identity)
    ]
    if compatible is not None:
        candidates = [artifact for artifact in candidates if compatible(artifact)]
    if not candidates:
        if reuse not in ("latest", "none"):
            raise BruitRequired("Selected Bruit is unavailable or incompatible with these camera settings")
        raise BruitRequired("Record a new Bruit for these camera settings")
    return max(candidates, key=lambda entry: entry["completed_at"])


def load_dark_reference(
    root, sample, reuse, roi, precision, stop, *, compatible=None, retain_blocks=True
):
    artifact = select_dark_artifact(root, sample, reuse, compatible=compatible)
    path = artifact_file(root, artifact)
    blocks = []
    with h5py.File(path, "r") as file:
        raw = file["raw_data"]
        if raw.ndim != 3 or not all(0 < size <= 8192 for size in raw.shape[1:]):
            raise ValueError("Invalid Bruit frame geometry")
        count, width, height = raw.shape
        if not count or (precision and count < 8):
            raise ValueError("Precision mode requires at least eight Bruit frames" if precision else "Bruit is empty")
        if roi and (roi.width, roi.height) != (width, height):
            raise BruitRequired("Selected ROI and Bruit have different detector geometry")
        wavelengths = np.asarray(file["wavelengths"][:], dtype=float)
        timedelays = np.asarray(file["timedelays"][:], dtype=float)
        if (wavelengths.shape != (width,) or timedelays.shape != (height,)
                or not np.isfinite(wavelengths).all() or not np.isfinite(timedelays).all()):
            raise ValueError("Bruit axes do not match detector geometry")
        image_sum = np.zeros((width, height), dtype=np.float64)
        block_count = min(16, count // 2) if precision else 1
        block_width = count // block_count
        # Preserve the precision grouping even when spectral SE uses a fixed
        # background. Only ordinary ROI and band errors require dark blocks.
        block_sum = np.empty_like(image_sum) if precision else image_sum
        for block in range(block_count):
            start = block * block_width
            end = (block + 1) * block_width if block + 1 < block_count else count
            if precision:
                block_sum.fill(0)
            for offset in range(start, end, 4):
                if stop.is_set():
                    return None
                block_sum += np.sum(raw[offset:min(end, offset + 4)], axis=0, dtype=np.float64)
            if precision:
                image_sum += block_sum
                if retain_blocks:
                    section = block_sum[roi.slices] if roi else block_sum
                    blocks.append(section / (end - start))
        image_sum /= count
        if not np.isfinite(image_sum).all():
            raise ValueError("Bruit contains invalid detector counts")
        attrs = file["metadata"].attrs
        return DarkReference(
            artifact["id"],
            artifact,
            image_sum,
            tuple(blocks),
            wavelengths,
            timedelays,
            str(attrs.get("time_scale", "")),
            str(attrs.get("description", "")),
        )


def capture_digest(file):
    """Bind immutable input settings to the first confirmed pair, excluding mutable status."""
    meta = file["metadata"]
    keys = ("configuration", "machine_before", "bruit_artifact_id", "bruit_artifact",
            "spectral_reference", "time_scale", "photodiode_mode")
    snapshot = {key: meta.attrs.get(key) for key in keys}
    for path in ("metadata/spectral_calibration_json", "metadata/time_calibration_json", "oscilloscope/profile_json"):
        if path in file:
            snapshot[path] = file[path].asstr()[()]
    if "voice_note" in meta:
        snapshot["voice_sha256"] = meta["voice_note"].attrs["sha256"]
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode("utf-8"))
    for name in ("wavelengths", "timedelays"):
        digest.update(file[name][...].tobytes())
    return digest.hexdigest()


class PairedRecording:
    def __init__(self, path: Path, dark: DarkReference, config: dict, machine: dict):
        self.file = h5py.File(path, "x")
        try:
            config = dict(config)
            voice = config.pop("sample_voice", None)
            self.note_info = note_metadata(voice)
            self.file.create_dataset("wavelengths", data=dark.wavelengths)
            self.file.create_dataset("timedelays", data=dark.timedelays)
            self.file["timedelays"].attrs["unit"] = dark.time_scale
            self.file.create_dataset("background", data=dark.image)
            # Link to the lossless raw Bruit while retaining the exact mean used in this run.
            project_root = path.parent.parent
            bruit = project_root / dark.artifact["h5"]["path"]
            relative_bruit = Path(os.path.relpath(bruit, path.parent)).as_posix()
            self.file["bruit"] = h5py.ExternalLink(relative_bruit, "/")
            self.metadata = self.file.create_group("metadata")
            if machine.get("spectral_calibration_id"):
                self.file["wavelengths"].attrs["unit"] = "nm"
                self.metadata.attrs["spectral_calibration_id"] = machine["spectral_calibration_id"]
                if machine.get("spectral_valid_columns") is not None:
                    axis = self.file["wavelengths"]
                    axis.attrs["calibration_valid_columns"] = machine["spectral_valid_columns"]
                    axis.attrs["calibration_outside_span"] = "model_extrapolation"
            self.metadata.attrs.update({
                "phase": "PAIRED", "measurement_type": "absorption",
                "status": "recording", "frame_count": 0, "pair_count": 0,
                "time_scale": dark.time_scale, "description": dark.description,
                "bruit_artifact_id": dark.identity,
                "bruit_artifact": json.dumps(dark.artifact["h5"], allow_nan=False),
                "configuration": json.dumps(config, allow_nan=False),
                "analysis": config.get("method", "mean_pair_od"),
                "paired_map_analysis": "mean_pair_od",
                "beam_state_source": "operator_first_frame",
                "camera_sequence_source": ("dcam_framestamp" if machine.get("readout_backend") == "tango"
                                           else "his_frame_index" if config.get("native_sequence") else "camera_ring"),
            })
            write_sample_notes(self.metadata, config.get("sample_description"), voice)
            write_instrument_metadata(self.metadata.attrs, machine)
            # Use the exact H5 snapshot for project history, even if a caller
            # later changes the in-memory camera configuration.
            self.machine_before = json.loads(self.metadata.attrs["machine_before"])
            self.machine_after = None
            self.sequence = self.file.create_dataset("camera_sequence", (0,), maxshape=(None,), dtype="i8")
            self.times = self.file.create_dataset("camera_timestamp_ms", (0,), maxshape=(None,), dtype="f8")
            self.roles = self.file.create_dataset("beam_on", (0,), maxshape=(None,), dtype="i1")
            self.roles.attrs["unknown"] = -1
            # frame_count includes raw evidence from unclassified and unmatched frames.
            self.committed = self.metadata.create_dataset("committed_pairs", data=np.int64(0))
            self.digests = self.file.create_dataset("raw_sha256", (0,), maxshape=(None,), dtype="S64")
            self.raw = None
            self.frame_count = 0
            self.file.flush()
        except BaseException:
            self.file.close()
            raise

    def append(self, image, sequence, timestamp, role):
        if self.raw is None:
            self.raw = self.file.create_dataset(
                "raw_data", shape=(0, *image.shape), maxshape=(None, *image.shape),
                dtype=image.dtype, chunks=(1, *image.shape),
            )
        if image.shape != self.raw.shape[1:] or image.dtype != self.raw.dtype:
            raise ValueError("Camera frame format changed during paired recording")
        # DCAM delivers a transposed view. Share its C-order conversion
        # between h5py and the digest instead of copying it for each.
        image = np.ascontiguousarray(image)
        index = self.frame_count
        for dataset, value in ((self.raw, image), (self.sequence, sequence),
                               (self.times, timestamp), (self.roles, role)):
            dataset.resize(index + 1, axis=0)
            dataset[index] = value
        self.digests.resize(index + 1, axis=0)
        self.digests[index] = hashlib.sha256(image).hexdigest().encode("ascii")
        self.frame_count += 1
        self.metadata.attrs["frame_count"] = self.frame_count
        self.file.flush()

    def commit_pair(self):
        """Publish only after continuity, optional waveform matching and pair analysis."""
        if self.frame_count != 2 * (int(self.committed[()]) + 1):
            raise ValueError("A pair requires exactly two new frames")
        if self.frame_count == 2:
            self.metadata.attrs["capture_sha256"] = capture_digest(self.file)
        self.file.flush()
        self.committed[()] = self.frame_count // 2
        self.file.flush()

    def finish(self, analysis, status: dict[str, Any], kinetics=None):
        try:
            if self.machine_after is not None:
                write_instrument_metadata(self.metadata.attrs, None, self.machine_after)
            self.file.create_dataset("paired_od", data=analysis.map())
            self.file.create_dataset("valid_pair_count", data=analysis.valid_count)
            self.file.create_dataset("roi_block_means_mod", data=analysis.block_mean)
            if kinetics is not None:
                self.file.create_dataset("kinetics_time", data=kinetics.time)
                if kinetics.values is not None:
                    self.file.create_dataset("kinetics_od_mod", data=kinetics.values)
                if kinetics.errors is not None:
                    self.file.create_dataset("kinetics_standard_error_mod", data=kinetics.errors)
                if hasattr(kinetics, "corrected_map"):
                    corrected = self.file.create_dataset("paired_od_spectral_corrected", data=kinetics.corrected_map())
                    corrected.attrs.update(unit="OD", method="pair_cubic_pool")
                    self.file.create_dataset("spectrum_wavelength_nm", data=kinetics.wavelengths)
                    if kinetics.spectrum is not None:
                        self.file.create_dataset("spectrum_od_mod", data=kinetics.spectrum)
                    if kinetics.spectrum_errors is not None:
                        self.file.create_dataset("spectrum_standard_error_mod", data=kinetics.spectrum_errors)
            self.metadata.attrs["summary"] = json.dumps(status, allow_nan=False)
            self.metadata.attrs["pair_count"] = status["pairs_recorded"]
            self.metadata.attrs["status"] = status["status"]
        finally:
            self.file.close()
