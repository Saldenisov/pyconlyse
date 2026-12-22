"""Numerical and serialization contracts independent of motion, Tango and cameras."""

from hashlib import blake2b
import json
from types import SimpleNamespace

import numpy as np
import pytest

from DeviceServers.control.laser_pointing import alignment_journal
from DeviceServers.control.laser_pointing.alignment_results import AlignmentStage, ContourMeasurement, retain_best


STAGE = AlignmentStage("mirror", ("point1", "point4"), "fine", 2, .5)


def test_reference_shift_does_not_change_contour_score_or_tie_threshold():
    shape = {"roundness_error_pct": 4., "roundness_pct": 96.}
    for ref in [(0., 0.), (800., -300.)]:
        sample = ContourMeasurement(ref, (11., 8.), {"roundness_pct": 91.}, shape)
        assert sample.score == 4.
        assert not sample.improved(4.5, .5)
        assert sample.improved(4.51, .5)
        assert sample.signature == (11., 8., 96., 0.)
        live = sample.progress(STAGE, 1., (2., 3.))
        stored = sample.observation(STAGE, 1., (2., 3.), index=8, elapsed_s=2., group_index=3)
        assert live["delta_px"] == [ref[0] - 11., ref[1] - 8.]
        assert stored["error_px"] == stored["roundness_error_pct"] == 4.
        assert stored["diaphragm"] == stored["actuator_group"] == 3
        assert stored["requested_motor_step"] == 1. and stored["motor_step"] == .5
        assert "beam_shape" not in stored and live["beam_shape"] == shape
        for key in live.keys() & stored.keys():
            assert live[key] == stored[key]
        live["delta_px"][0] = 0.
        assert stored["delta_px"] == sample.delta


@pytest.mark.parametrize("score,replace", [(3.9, True), (4., False), (4.1, False)])
def test_stage_retains_previous_position_unless_score_improves(score, replace):
    result = SimpleNamespace(best_position=(5., 7.), best_score=score)
    previous = {"position": (1., 2.), "score": 4.}
    best = retain_best(result, previous)
    assert (best is previous) is not replace
    assert best["position"] == ((5., 7.) if replace else (1., 2.))
    assert previous["score"] == 4.


@pytest.mark.parametrize("learned", [True, False])
def test_centering_record_distinguishes_signed_delta_from_learned_residual(learned):
    record = {
        "confirmed": False, "position": (5., 7.), "quality": {"median": 2.},
        "measurements": [{"delta_px": [x, -2.], "residual_px": [1., 1.],
                          "roundness_error_pct": x, "ellipticity_error_pct": 3.} for x in (2., 6., 4.)],
        "proposal_kind": "calibration_probe",
    }
    value = STAGE.centering_observation(record, {"shape_metric": "elliptical_intensity"}, index=1,
                                        elapsed_s=2., group_index=2, learned_mode=learned)
    assert value["roundness_error_pct"] == 4.
    assert value["delta_px"] == ([1., 1.] if learned else [4., -2.])
    assert not value["confirmed"] and "measurements" not in value["confirmation"]
    assert value["score_metric"] == "centering_error_px"


def test_session_and_disk_journal_keep_distinct_source_rules():
    value = alignment_journal.session_event("reference_accepted", session_id="run", status="accepted",
                                           timestamp="t", details={"session_id": "original", "source": "manual"})
    assert json.loads(value)["session_id"] == "original" and json.loads(value)["source"] == "manual"
    for event, source in [("manual_step", "manual"), ("controller_started", "system"), ("search_step", "automatic")]:
        entry = alignment_journal.journal_entry(event, timestamp="t", session_id="run", controller="controller",
                                                camera="camera", details={"step": .5})
        assert entry["source"] == source and entry["step"] == .5


def test_repeated_passive_frame_is_rejected_before_profile_fitting():
    image = np.zeros((3, 5), dtype=np.uint16)
    digest = blake2b(image.tobytes(), digest_size=16).hexdigest()
    result = alignment_journal.manual_image_evidence([SimpleNamespace(name="Image", value=image)], [digest])
    assert result == {"valid": False, "reason": "camera_frame_unchanged", "frame_id": digest}


def test_aperture_combines_contour_and_relative_rms_but_keeps_signed_pixel_offset():
    from DeviceServers.control.laser_pointing.aperture_results import aperture_shape

    records = [
        {"phase": "open", "cycle": 1, "aperture_position": 100., "centroid": [0., 0.],
         "shape": {"roundness_error_pct": 4., "sigma_major_px": 10., "centering_error_px": .5}},
        {"phase": "closed", "cycle": 1, "aperture_position": 10., "centroid": [4., -3.],
         "shape": {"roundness_error_pct": 6., "sigma_major_px": 10., "centering_error_px": 1.}},
    ]
    shape = aperture_shape(records, "iris", 10., 100., {}, centering_mode=True, learned_mode=False)
    assert shape["aperture_centre_drift_px"] == 2.5
    assert shape["roundness_error_pct"] == 5. + .5 * 25.
    assert shape["centering_error_px"] == 5.
    assert shape["delta_px"] == [4., -3.]
    assert "aperture_trace" not in records[-1]["shape"]


@pytest.mark.parametrize("pulses,expected", [([1., 2., 4.], 1.4826), ([1., 2.], None), ([1., 2., -1., 4.], None)])
def test_symmetry_requires_every_pulse_valid_and_at_least_three(monkeypatch, pulses, expected):
    from DeviceServers.control.laser_pointing import beam_elliptical_symmetry
    from DeviceServers.control.laser_pointing.aperture_results import intensity_symmetry

    seed = {"centre": [5., 7.]}

    def metric(image, *, gaussian_fit, **kwargs):
        assert gaussian_fit is seed
        return {"valid": image.item() > 0, "symmetry_error_pct": image.item()}

    monkeypatch.setattr(beam_elliptical_symmetry, "elliptical_intensity_symmetry", metric)
    geometry = {"gaussian_fits": {"closed": seed, "open": {"centre": [3., 5.]}}}
    records = [{"image": np.array([4.]), "raw_frames": [np.array([value]) for value in pulses]}]
    result = intensity_symmetry(records, geometry, {})
    assert result["symmetry_pulse_scatter_pct"] == expected
    assert result["intensity_symmetry"]["valid"] is (expected is not None)


def test_fast_verification_does_not_report_zero_repeatability():
    from DeviceServers.control.laser_pointing.aperture_results import verification_quality

    config = dict(fast_alignment=True, centering_tolerance_px=1., ellipticity_tolerance_pct=7.,
                  centering_strategy="learned_response", response_measurement_noise_px=.1)
    measurement = dict(residual_px=[.4, .3], centering_error_px=.5, ellipticity_error_pct=5., roundness_error_pct=3.)
    quality = verification_quality([measurement], config)
    assert quality["centering_passed"] and quality["residual_noise_px"] is None
    assert quality["centering_repeatability"]["scatter"] is None
    with pytest.raises(ValueError, match="at least 3"):
        verification_quality([measurement], dict(config, fast_alignment=False))
