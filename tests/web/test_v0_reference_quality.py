from pathlib import Path
import sys

from flask import Flask
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import v0_reference_quality as quality


PAIR = {
    "wavelengths": [375, 500, 600, 725],
    "without_electrons": [2, 4, 6, 8],
    "with_electrons": [1, 2, 3, 4],
}


@pytest.mark.parametrize("reverse", [False, True])
def test_reference_model_uses_off_over_on_at_its_calibration_pixels(reverse):
    pair = {key: values[::-1] if reverse else values for key, values in PAIR.items()}
    np.testing.assert_array_equal(quality.reference_features(pair, np.array([380, 520, 699])), [2, 2, 2])


@pytest.mark.parametrize("update", [
    {"wavelengths": [400, 500, 600, 725]},
    {"wavelengths": [375, 500, 500, 725]},
    {"with_electrons": [0, 0, 0, 0]},
    {"with_electrons": [1, 2, None, 4]},
])
def test_reference_model_rejects_unsupported_or_dark_pairs(update):
    with pytest.raises(ValueError):
        quality.reference_features({**PAIR, **update}, np.array([380, 520, 699]))


def test_quality_endpoint_applies_the_calibrated_scaler_and_returns_milli_od(monkeypatch):
    class Model:
        def inplace_predict(self, features):
            np.testing.assert_array_equal(features, [[2, 2, 2]])
            return np.array([450.0])

    monkeypatch.setattr(quality, "_load_model", lambda _path: (
        Model(), np.array([380, 520, 699]), np.ones(3), np.full(3, 0.5),
    ))
    app = Flask(__name__)
    app.post("/predict")(quality.predict_reference_quality)
    client = app.test_client()
    assert client.post("/predict", json=PAIR).get_json() == {
        "model": "ELYSE XGBoost UV", "predicted_noise_mod": 4.5,
    }
    assert client.post("/predict", json={**PAIR, "with_electrons": [0, 0, 0, 0]}).status_code == 422


def test_stability_metrics_are_symmetric_and_wasserstein_uses_wavelength_units():
    axis = np.array([400., 440., 550., 650.])
    off, on = np.array([10., 1., 1., 1.]), np.array([1., 1., 10., 1.])
    forward = quality.stability_features(axis, off, on)
    np.testing.assert_allclose(forward, quality.stability_features(axis, on, off), atol=1e-14)
    np.testing.assert_allclose(forward[2], (9 / 13) * 150)
    np.testing.assert_allclose(quality.stability_features(axis, off, off), np.zeros(5))


def test_logistic_probability_uses_the_exported_threshold(monkeypatch):
    model = {"intercept": 0., "target_mod": 5., "accept_probability": 0.6}
    monkeypatch.setattr(quality, "_load_logistic", lambda _path: (
        model, np.array([380, 520, 699]), np.zeros(5), np.ones(5), np.zeros(5),
    ))
    app = Flask(__name__)
    app.post("/predict")(quality.predict_reference_quality)
    response = app.test_client().post("/predict", json={**PAIR, "method": "logistic"})
    assert response.get_json() == {"model": "ELYSE logistic", "probability": 0.5,
                                   "target_mod": 5., "accept_probability": 0.6}
