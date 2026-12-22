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
