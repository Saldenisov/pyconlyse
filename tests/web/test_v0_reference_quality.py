from pathlib import Path
import sys
from threading import Event, RLock
from types import SimpleNamespace

from flask import Flask
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import v0_reference_quality as quality
import pump_probe_v0_api_tango_run as tango_run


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


def test_scan_replaces_rejected_cycles_without_writing_them_to_the_measurement(monkeypatch, tmp_path):
    axis = np.array([380., 500., 700.])
    accepted, rejected, orders = [], [], []

    class Model:
        def inplace_predict(self, features):
            return features[:, 0] * 100

    monkeypatch.setattr(tango_run, "load_scan_quality_model", lambda: (
        Model(), axis, np.zeros(3), np.ones(3),
    ))

    def cycle(score):
        frames = np.ones((6, 3))
        frames[3] = 2
        frames[5] = 1 + score
        return SimpleNamespace(frames=frames, packet=f"shot-{score}", metadata={"packet_cycle_index": 0})

    class Adapter:
        capabilities = {"config_fingerprint": "fixture"}
        cleanup_errors = []
        pending_order = None

        def open(self):
            return axis

        def move_to(self, point):
            return point

        def acquire_batch(self, _run_id, _point, remaining):
            orders.append(remaining)
            cycles = [cycle(8), cycle(3)] if len(orders) == 1 else [cycle(4)]
            return SimpleNamespace(cycles=cycles, rejected=[])

        def acknowledge_cycle(self):
            pass

        def close(self):
            return None

    class Writer:
        run_id = "test"

        def artifacts(self):
            return {"frame_counts": [len(accepted)]}

        def od_for_delay(self, _index):
            return np.zeros(3)

        def record_tango_cycle(self, _point, _frames, _target, _readback, packet, metadata):
            accepted.append((packet, metadata["reference_quality"]))
            return [0.] * 3

        def record_rejected_transport(self, packet, metadata, _reason):
            rejected.append((packet, metadata["reference_quality"]))

        def flush_transport(self):
            pass

    scan = SimpleNamespace(positions=[0.0], delays=[0.0], shots_per_point=2)
    plan = SimpleNamespace(scan_plan=scan, hardware_config={}, profile={
        "reference_quality": {"max_mod": 5}, "max_rejected_cycles": 20,
    }, dg645_recall={}, to_dict=lambda: {"output_context": {"output_dir": str(tmp_path)},
                                       "quality_rejection_budget": 20, "dg645": {}})
    api = SimpleNamespace(
        np=np, TangoRawAdapter=lambda *_args, **_kwargs: Adapter(), _tango_proxy=None,
        _native_run_directory=lambda _path: tmp_path, V0TangoRunWriter=lambda *_args, **_kwargs: Writer(),
        TRANCON_GROUPS=["BGI", "BGII", "IeI", "IeII", "I0I", "I0II"],
        apply_detector_filters=lambda frames, _profile: {
            "accepted_indices": range(len(frames)), "rejected_indices": [],
            "details": {}, "reasons": [[] for _ in frames],
        }, AcquisitionCancelled=InterruptedError,
    )
    controller = tango_run.bind(api)()
    controller._lock = RLock()
    controller._tango_context_id = "run"
    controller._tango_stop_event = Event()
    controller._tango_reset_requested = False
    controller._tango_rejected_cycles = controller._tango_quality_rejected_cycles = 0
    outcome = []
    controller._finalize_run_locked = lambda status, error: outcome.append((status, error))
    controller._run_tango_loop({"plan": plan, "stop": controller._tango_stop_event, "id": "run",
                                "checkpoint": None, "settings": {}, "sample_name": "test", "done": Event()})
    assert outcome == [("completed", "")]
    assert orders == [2, 1]
    assert [packet for packet, _ in accepted] == ["shot-3", "shot-4"]
    assert rejected[0][0] == "shot-8"
    assert rejected[0][1]["predicted_noise_mod"] == 8
    assert controller._total_pulses == 2
    assert controller._tango_quality_rejected_cycles == 1
