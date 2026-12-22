"""Archive measured V0 Alignment cycles in the historical spectra layout."""

import logging
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

import h5py
import numpy as np
from flask import jsonify, request

from pump_probe_v0_phase import LEGACY_CLASSIFIER

from v0_reference_quality import (
    load_scan_quality_model, quality_model_folder, scan_reference_quality, validate_quality_filter,
)

_LOG = logging.getLogger(__name__)
_ARCHIVE_LOCK = Lock()
_PREDICT_LOCK = Lock()
_GROUPS = ("bg1", "bg2", "ie1", "ie2", "i01", "i02")
_ARCHIVE_FORMAT = "v0-live-reference-quality-v1"


@lru_cache(maxsize=1)
def _archive_wavelengths(model_folder):
    return np.loadtxt(model_folder / "ELYSE_wavelengths.txt")


def archive_path():
    return Path(os.environ.get("PYCONLYSE_V0_LIVE_SPECTRA_ARCHIVE", "E:/spectra_raw.live.h5"))


def archive_cycle(path, cycle, verdict):
    axis = np.asarray(cycle["wavelengths"], dtype=float)
    raw = np.asarray(cycle["groups"], dtype=float)
    if (axis.ndim != 1 or axis.size < 2 or not np.isfinite(axis).all() or np.any(np.diff(axis) <= 0)
            or raw.shape != (6, axis.size) or not np.isfinite(raw).all()
            or np.any(raw < 0) or np.any(raw > 65535) or np.any(raw != np.trunc(raw))):
        raise ValueError("Cycle cannot be saved as historical uint16 detector counts")

    classifier = cycle.get("phase_classifier_version", LEGACY_CLASSIFIER)
    score = verdict["predicted_noise_mod"]
    records = dict(zip(_GROUPS, raw.astype("uint16"), strict=True))
    records.update(timestamp=np.asarray([cycle["time"]]), cycle_id=np.bytes_(cycle["id"]),
                   faraday_closed=cycle["faraday_closed"], camera=np.bytes_(cycle["camera"]),
                   phase_classifier_version=np.bytes_(classifier),
                   predicted_noise_mod=np.nan if score is None else score,
                   max_mod=verdict["max_mod"], selection=(-1 if score is None else int(verdict["accepted"])))
    with _ARCHIVE_LOCK, h5py.File(path, "a") as archive:
        if not archive.keys() and not archive.attrs:
            archive.create_dataset("wavelengths", data=axis)
            for name, value in records.items():
                sample = np.asarray(value)
                dtype = {"cycle_id": "S64", "camera": "S256", "phase_classifier_version": "S64"}.get(name, sample.dtype)
                archive.create_dataset(name, shape=(0, *sample.shape), maxshape=(None, *sample.shape), dtype=dtype,
                                       compression="lzf" if name in _GROUPS else None)
            archive.attrs.update(format=_ARCHIVE_FORMAT, rows=0)
        if (archive.attrs.get("format") != _ARCHIVE_FORMAT
                or not np.allclose(archive["wavelengths"][:], axis, atol=1e-4, rtol=0)):
            raise ValueError("Archive calibration differs from this V0 cycle")
        count = int(archive.attrs["rows"])
        if "phase_classifier_version" not in archive:
            archive.create_dataset("phase_classifier_version", shape=(count,), maxshape=(None,), dtype="S64",
                                   fillvalue=np.bytes_(LEGACY_CLASSIFIER))
        if any(len(archive[name]) < count for name in records):
            raise ValueError("Archive has missing committed data")
        for name in records:
            if len(archive[name]) > count:
                archive[name].resize(count, axis=0)
        # A browser can retry the same camera cycle within the bounded live buffer.
        if records["cycle_id"] in archive["cycle_id"][max(0, count - 128):count]:
            return
        for name, value in records.items():
            dataset = archive[name]
            dataset.resize(count + 1, axis=0)
            dataset[count] = value
        archive.flush()
        archive.attrs.modify("rows", count + 1)
        archive.flush()


def evaluate_live_cycle(get_cycle):
    request.max_content_length = 2048
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or set(payload) != {"cycle", "max_mod", "archive"}:
        return jsonify(error="Expected a V0 live cycle, quality threshold and archive option"), 400
    identifier = payload["cycle"]
    if not isinstance(identifier, str) or not 1 <= len(identifier) <= 64 or type(payload["archive"]) is not bool:
        return jsonify(error="Invalid V0 live cycle or archive option"), 400
    try:
        limit = validate_quality_filter({"max_mod": payload["max_mod"]})["max_mod"]
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    cycle = get_cycle(identifier)
    if cycle is None:
        return jsonify(error="Live cycle expired"), 409

    try:
        with _PREDICT_LOCK:
            verdict = scan_reference_quality(
                list(cycle["wavelengths"]), cycle["groups"], load_scan_quality_model(), limit,
                classifier_version=cycle.get("phase_classifier_version", LEGACY_CLASSIFIER),
            )
    except ValueError as exc:
        verdict = {"predicted_noise_mod": None, "accepted": False, "reason": str(exc), "max_mod": limit}

    archive_error = None
    if payload["archive"]:
        try:
            # Each file declares the calibration, and the historical axes live with the model.
            calibration = _archive_wavelengths(quality_model_folder())
            if not np.allclose(calibration, cycle["wavelengths"], rtol=0, atol=1e-4):
                raise ValueError("Wavelengths differ from the historical archive calibration")
            archive_cycle(archive_path(), cycle, verdict)
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            _LOG.warning("V0 cycle archive write failed: %s", exc)
            archive_error = str(exc)
    return jsonify(**verdict, archived=payload["archive"] and archive_error is None, archive_error=archive_error)
