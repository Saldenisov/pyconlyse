"""Inference for the ELYSE UV reference-pair stability model."""

import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np
from flask import jsonify, request

from pump_probe_v0_phase import LEGACY_CLASSIFIER, LIT_CLASSIFIERS, ELECTRON_NEXT_CLASSIFIER


_FEATURES = 115
LOGISTIC_FEATURE_NAMES = ("cosine", "relative_euclidean", "wasserstein_nm", "spectral_asymmetry", "intensity_ratio")
_PREDICTION_LOCK = Lock()
_LOG = logging.getLogger(__name__)


def reference_bands(payload, training_wavelengths):
    keys = ("wavelengths", "without_electrons", "with_electrons")
    if not isinstance(payload, dict) or set(payload) != set(keys):
        raise ValueError("Expected the wavelength axis and two dark-corrected reference spectra")
    vectors = [payload[key] for key in keys]
    if any(not isinstance(vector, list) or not 2 <= len(vector) <= 4096 for vector in vectors):
        raise ValueError("Invalid reference spectrum size")
    axis, off, on = (np.asarray(vector) for vector in vectors)
    if any(vector.shape != (len(axis),) or vector.dtype.kind not in "iuf" or not np.isfinite(vector).all()
           for vector in (axis, off, on)):
        raise ValueError("Reference spectra and wavelengths must be finite and have the same size")
    if axis[0] > axis[-1]:
        axis, off, on = axis[::-1], off[::-1], on[::-1]
    if np.any(np.diff(axis.astype(float)) <= 0):
        raise ValueError("The wavelength axis must be strictly monotonic")
    if axis[0] > training_wavelengths[0] or axis[-1] < training_wavelengths[-1]:
        raise ValueError("The measured wavelengths do not cover the model calibration band")
    off_bins = np.interp(training_wavelengths, axis, off)
    on_bins = np.interp(training_wavelengths, axis, on)
    if np.any(off_bins <= 0) or np.any(on_bins <= 0):
        raise ValueError("Insufficient light in the model calibration band after dark subtraction")
    return off_bins, on_bins


def reference_features(payload, training_wavelengths):
    off_bins, on_bins = reference_bands(payload, training_wavelengths)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        ratio = off_bins / on_bins
    if not np.isfinite(ratio).all():
        raise ValueError("Invalid reference ratio after dark subtraction")
    return ratio


def stability_features(wavelengths, off, on):
    """Swap-invariant distances and asymmetry for one pair or a batch of pairs."""
    off_norm = np.linalg.norm(off, axis=-1, keepdims=True)
    on_norm = np.linalg.norm(on, axis=-1, keepdims=True)
    cosine = 0.5 * np.sum((off / off_norm - on / on_norm) ** 2, axis=-1)
    euclidean = 2 * np.linalg.norm(off - on, axis=-1) / (off_norm + on_norm).squeeze(-1)
    off_sum = off.sum(axis=-1, keepdims=True)
    on_sum = on.sum(axis=-1, keepdims=True)
    cumulative = np.cumsum(off / off_sum - on / on_sum, axis=-1)
    wasserstein = np.sum(np.abs(cumulative[..., :-1]) * np.diff(wavelengths), axis=-1)
    left = wavelengths <= (wavelengths[0] + wavelengths[-1]) / 2
    log_ratio = np.log(off) - np.log(on)
    asymmetry = np.abs(log_ratio[..., left].mean(axis=-1) - log_ratio[..., ~left].mean(axis=-1))
    amplitude = np.abs(np.log(off_sum) - np.log(on_sum)).squeeze(-1)
    return np.stack((cosine, euclidean, wasserstein, asymmetry, amplitude), axis=-1)


@lru_cache(maxsize=1)
def calibration_band(folder):
    axis = np.loadtxt(folder / "ELYSE_wavelengths.txt")
    if axis.shape != (1024,) or not np.isfinite(axis).all() or np.any(np.diff(axis) <= 0):
        raise ValueError("Invalid ELYSE UV training wavelength calibration")
    start, stop = (int(np.argmin(np.abs(axis - nm))) for nm in (380, 700))
    return slice(start, stop), axis[start:stop]


@lru_cache(maxsize=1)
def _load_model(folder):
    from xgboost import Booster

    # Match the 380–700 nm stride in server_ML.ipynb and ELYSE_scaler.joblib.
    _, band = calibration_band(folder)
    wavelengths = band[::len(band) // 100]
    with np.load(folder / "ELYSE_scaler.npz", allow_pickle=False) as arrays:
        mean, scale = arrays["mean"], arrays["scale"]
    model = Booster(params={"nthread": 1})
    model.load_model(folder / "ELYSE_xgb.ubj")
    model.set_param({"nthread": 1})
    if (wavelengths.shape != (_FEATURES,) or mean.shape != wavelengths.shape or scale.shape != mean.shape
            or model.num_features() != _FEATURES or not np.isfinite(mean).all()
            or not np.isfinite(scale).all() or np.any(scale <= 0)):
        raise ValueError("ELYSE model, scaler and wavelength calibration disagree")
    return model, wavelengths, mean, scale


@lru_cache(maxsize=1)
def _load_logistic(folder):
    model = json.loads((folder / "ELYSE_logistic.json").read_text(encoding="utf-8"))
    if model["features"] != list(LOGISTIC_FEATURE_NAMES):
        raise ValueError("The ELYSE logistic model uses different reference features")
    mean, scale, weights = (np.asarray(model[key], dtype=float) for key in ("mean", "scale", "weights"))
    if (any(values.shape != (len(LOGISTIC_FEATURE_NAMES),) or not np.isfinite(values).all()
            for values in (mean, scale, weights)) or np.any(scale <= 0)
            or not all(np.isfinite(model[key]) for key in ("intercept", "target_mod", "accept_probability"))
            or model["target_mod"] <= 0 or not 0 <= model["accept_probability"] <= 1):
        raise ValueError("The ELYSE logistic model parameters are invalid")
    _, band = calibration_band(folder)
    return model, band, mean, scale, weights


def _logistic_prediction(payload, model_data):
    model, band, mean, scale, weights = model_data
    off, on = reference_bands(payload, band)
    features = stability_features(band, off, on)
    logit = float(((np.log10(np.maximum(features, 1e-12)) - mean) / scale) @ weights + model["intercept"])
    if not np.isfinite(logit):
        raise ValueError("The model requires positive, finite reference spectra")
    probability = float(1 / (1 + np.exp(-np.clip(logit, -700, 700))))
    return jsonify(model="ELYSE logistic", probability=probability, target_mod=model["target_mod"],
                   accept_probability=model["accept_probability"])


def quality_model_folder():
    return Path(os.environ.get("PYCONLYSE_V0_QUALITY_MODEL_DIR") or Path.home() / ".pyconlyse/v0-reference-quality")


def load_scan_quality_model():
    try:
        return _load_model(quality_model_folder())
    except (OSError, ImportError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        raise ValueError("The ELYSE XGBoost model is unavailable for scan filtering") from exc


def validate_quality_filter(value):
    if not isinstance(value, dict) or set(value) != {"max_mod"}:
        raise ValueError("Reference quality filter requires a maximum predicted SD in mOD")
    limit = value["max_mod"]
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 < limit <= 1000:
        raise ValueError("Maximum predicted SD must be greater than 0 and at most 1000 mOD")
    return {"max_mod": float(limit)}


def xgboost_noise(payload, model_data):
    model, wavelengths, mean, scale = model_data
    features = (reference_features(payload, wavelengths) - mean) / scale
    if not np.isfinite(features).all() or np.max(np.abs(features)) > np.finfo(np.float32).max:
        raise ValueError("Reference ratios are outside the numerical range of the model")
    # Historical target: spectral standard deviation in OD × 100000.
    mod = float(model.inplace_predict(features[None, :])[0]) / 100
    if not np.isfinite(mod) or mod < 0:
        raise ValueError("No valid spectral noise prediction")
    return mod


def scan_reference_quality(wavelengths, frames, model_data, limit, *, classifier_version=LEGACY_CLASSIFIER):
    dark, on, off = (np.asarray(frames[index], dtype=float) for index in (1, 3, 5))
    pair = {
        "wavelengths": wavelengths,
        "without_electrons": (off - dark).tolist(),
        "with_electrons": (on - dark).tolist(),
    }
    _restore_training_phase(pair, classifier_version)
    try:
        mod = xgboost_noise(pair, model_data)
    except ValueError as exc:
        return {"accepted": False, "predicted_noise_mod": None, "max_mod": limit, "reason": str(exc)}
    return {"accepted": mod <= limit, "predicted_noise_mod": mod, "max_mod": limit,
            "reason": "" if mod <= limit else f"Predicted spectral SD {mod:.2f} mOD exceeds {limit:g} mOD"}


def _restore_training_phase(pair, classifier_version):
    # The historical reference model was trained on the original phase order.
    if classifier_version == ELECTRON_NEXT_CLASSIFIER:
        off, on = pair.get("without_electrons"), pair.get("with_electrons")
        if "without_electrons" in pair and "with_electrons" in pair:
            pair["without_electrons"], pair["with_electrons"] = on, off


def predict_reference_quality():
    request.max_content_length = 160 * 1024
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected a JSON reference pair"), 400
    method = payload.pop("method", "xgboost")
    classifier = payload.pop("phase_classifier_version", LEGACY_CLASSIFIER)
    if not isinstance(classifier, str) or classifier not in LIT_CLASSIFIERS:
        return jsonify(error="Unknown V0 phase classifier"), 400
    if method == "xgboost":
        _restore_training_phase(payload, classifier)
    if method not in ("xgboost", "logistic"):
        return jsonify(error="Unknown reference quality model"), 400
    if not _PREDICTION_LOCK.acquire(blocking=False):
        return jsonify(error="The quality model is busy"), 429
    try:
        folder = quality_model_folder()
        try:
            model_data = _load_logistic(folder) if method == "logistic" else _load_model(folder)
        except (OSError, ImportError, ValueError, RuntimeError, KeyError, TypeError):
            _LOG.exception("Could not load the ELYSE UV stability model")
            return jsonify(error="The selected ELYSE quality model is unavailable on the Web server"), 503
        try:
            if method == "logistic":
                return _logistic_prediction(payload, model_data)
            mod = xgboost_noise(payload, model_data)
        except (ValueError, TypeError, OverflowError) as exc:
            return jsonify(error=str(exc)), 422
        return jsonify(model="ELYSE XGBoost UV", predicted_noise_mod=mod)
    finally:
        _PREDICTION_LOCK.release()
