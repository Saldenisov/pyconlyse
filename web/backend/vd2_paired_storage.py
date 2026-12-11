"""On-disk paired VD2 stream and immutable dark-reference selection."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any

import h5py
import numpy as np

from utilities.dataio.vd2_paired_integrity import inspect_paired_prefix
from vd2_project_manifest import MANIFEST_NAME, artifact_file, load_manifest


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


def load_dark_reference(root, sample, reuse, roi, precision, stop, *, compatible=None):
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
        for block in range(block_count):
            start = block * block_width
            end = (block + 1) * block_width if block + 1 < block_count else count
            block_sum = np.zeros_like(image_sum)
            for offset in range(start, end, 4):
                if stop.is_set():
                    return None
                block_sum += np.sum(raw[offset:min(end, offset + 4)], axis=0, dtype=np.float64)
            image_sum += block_sum
            if precision:
                blocks.append((block_sum[roi.slices] if roi else block_sum) / (end - start))
        image = image_sum / count
        if not np.isfinite(image).all():
            raise ValueError("Bruit contains invalid detector counts")
        attrs = file["metadata"].attrs
        return DarkReference(artifact["id"], artifact, image, tuple(blocks), wavelengths,
                             timedelays, str(attrs.get("time_scale", "")), str(attrs.get("description", "")))


class PairedRecording:
    def __init__(self, path: Path, dark: DarkReference, config: dict, machine: dict):
        self.file = h5py.File(path, "x")
        try:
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
                "phase": "PAIRED", "status": "recording", "frame_count": 0, "pair_count": 0,
                "time_scale": dark.time_scale, "description": dark.description,
                "bruit_artifact_id": dark.identity,
                "bruit_artifact": json.dumps(dark.artifact["h5"], allow_nan=False),
                "configuration": json.dumps(config, allow_nan=False),
                "machine_before": json.dumps(machine, allow_nan=False),
                "analysis": config.get("method", "mean_pair_od"),
                "paired_map_analysis": "mean_pair_od",
                "beam_state_source": "operator_first_frame",
                "camera_sequence_source": ("dcam_framestamp" if machine.get("readout_backend") == "tango"
                                           else "his_frame_index" if config.get("native_sequence") else "camera_ring"),
            })
            self.sequence = self.file.create_dataset("camera_sequence", (0,), maxshape=(None,), dtype="i8")
            self.times = self.file.create_dataset("camera_timestamp_ms", (0,), maxshape=(None,), dtype="f8")
            self.roles = self.file.create_dataset("beam_on", (0,), maxshape=(None,), dtype="i1")
            self.roles.attrs["unknown"] = -1
            self.raw = None
            self.frame_count = 0
            self._append_failed = False
            self.file.flush()
        except BaseException:
            self.file.close()
            raise

    def append(self, image, sequence, timestamp, role):
        if self._append_failed:
            raise RuntimeError("Cannot append after a failed paired H5 write")
        # A failed append leaves its raw tail intact for inspection.
        self._append_failed = True
        if self.raw is None:
            self.raw = self.file.create_dataset(
                "raw_data", shape=(0, *image.shape), maxshape=(None, *image.shape),
                dtype=image.dtype, chunks=(1, *image.shape),
            )
        if image.shape != self.raw.shape[1:] or image.dtype != self.raw.dtype:
            raise ValueError("Camera frame format changed during paired recording")
        index = self.frame_count
        for dataset, value in ((self.raw, image), (self.sequence, sequence),
                               (self.times, timestamp), (self.roles, role)):
            dataset.resize(index + 1, axis=0)
            dataset[index] = value
        self.file.flush()
        self.metadata.attrs.modify("frame_count", index + 1)
        self.file.flush()
        self.frame_count = index + 1
        self._append_failed = False

    def finish(self, analysis, status: dict[str, Any], kinetics=None):
        """Finalize from the stored prefix and publish status after flushing derived data."""
        reported_pairs = status["pairs_recorded"]
        status.update(frames_recorded=0, pairs_recorded=0)
        try:
            prefix = inspect_paired_prefix(self.file, confirmed_frames=self.frame_count)
            status.update(frames_recorded=prefix.frames, pairs_recorded=prefix.pairs)
            if prefix.problem:
                self._mark_failed(status, prefix.problem)
            elif self._append_failed:
                self._mark_failed(status, "Paired H5 frame write was interrupted")
            elif status["status"] == "completed" and (not prefix.pairs or prefix.frames % 2):
                self._mark_failed(status, "Paired H5 completion requires an even, nonzero frame count")
            if reported_pairs == prefix.pairs:
                self._write_analysis(analysis, kinetics)
            else:
                self._mark_failed(status, "In-memory analysis does not match the verified H5 pair count")
            self._write_summary(status)
        except Exception as exc:
            self._mark_failed(status, f"H5 finalization failed: {exc}")
            try:
                # Set failure first in case the error occurred at the final status flush.
                self.metadata.attrs.modify("status", "failed")
                self._write_summary(status)
            except Exception as recovery_error:
                exc.add_note(f"H5 failure status could not be saved: {recovery_error}")
            raise
        finally:
            self.file.close()

    @staticmethod
    def _mark_failed(status, error):
        status.update(status="failed", stop_reason="fault",
                      error=" | ".join(filter(None, (status.get("error"), error))))

    def _write_summary(self, status):
        self.metadata.attrs.modify("frame_count", status["frames_recorded"])
        self.metadata.attrs.modify("pair_count", status["pairs_recorded"])
        self.metadata.attrs["summary"] = json.dumps(status, allow_nan=False)
        self.file.flush()
        self.metadata.attrs.modify("status", status["status"])
        self.file.flush()

    def _write_analysis(self, analysis, kinetics):
        self.file.create_dataset("paired_od", data=analysis.map())
        self.file.create_dataset("valid_pair_count", data=analysis.valid_count)
        self.file.create_dataset("roi_block_means_mod", data=analysis.block_mean)
        if kinetics is None:
            return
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
