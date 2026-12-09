"""Software-only clipping acquisition and stage-order checks."""
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from DeviceServers.control.laser_pointing.aperture_capture import find_capture_window
from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing
from DeviceServers.control.laser_pointing.beam_metrics import beam_contour_symmetry


def test_capture_starts_fully_open_and_confirms_clipping_before_returning():
    moves = []
    def observe(value):
        moves.append(value)
        return {"visible": True, "area": min(1000., value * 30), "centroid": [40., 40.]}
    result = find_capture_window(10, observe)
    assert moves[0] == 100
    assert result["closed"] > 10
    assert moves[-2:] == [100., result["closed"]]
    assert result["clipping_detected"] and not result["target_reached"]
    assert len(result["trace"]) == len(moves)


def test_dim_pulse_alone_cannot_become_a_clipping_boundary():
    first = True
    def observe(value):
        nonlocal first
        area = 1000.
        if value < 100 and first:
            area, first = 400., False
        return {"visible": True, "area": area, "centroid": [40., 40.]}
    result = find_capture_window(10, observe)
    assert result["closed"] == 10
    assert result["target_reached"] and not result["clipping_detected"]


def test_dark_boundary_is_refined_with_iris_only_and_left_visible():
    moves = []
    def observe(value):
        moves.append(value)
        return {"visible": value >= 30, "area": 1000., "centroid": [40., 40.]}
    result = find_capture_window(10, observe)
    assert 30 <= result["closed"] < 33
    assert moves[-1] == result["closed"]
    assert not result["target_reached"]
    assert any(not sample["visible"] for sample in result["trace"])


def test_no_open_beam_never_produces_a_capture_window():
    moves = []
    with pytest.raises(ValueError, match="fully open"):
        find_capture_window(10, lambda value: moves.append(value) or {"visible": False})
    assert moves == [100]


def test_offset_gaussian_beam_finds_visible_clipping_before_nominal_dark_iris():
    y, x = np.indices((192, 192))
    beam = 220 * np.exp(-((x - 80)**2 + (y - 96)**2) / (2 * 12**2))
    def observe(value):
        frame = beam * (((x - 112)**2 + (y - 96)**2) <= value**2)
        try:
            shape = beam_contour_symmetry([frame], 10)
            return {"visible": True, "area": shape["illuminated_pixels"],
                    "centroid": shape["shape_centroid"]}
        except ValueError:
            return {"visible": False}
    assert not observe(5)["visible"]
    result = find_capture_window(5, observe)
    assert 5 < result["closed"] < 60
    assert observe(result["closed"])["visible"]
    assert result["clipping_detected"] and not result["target_reached"]


def test_full_sequence_is_coarse_then_medium_then_fine_for_both_mounts():
    c = object.__new__(DS_LaserPointing)
    c.ds_dict = {"Camera": "camera"}
    c.pid_groups = {"group1": ("point1", "point3"), "group2": ("point4", "point6")}
    c.controller_rules = {f"point{i}": {} for i in range(1, 7)}
    cfg = c._normalise_search_config({"mode": "capture_staged"})
    assert c._point_stages(cfg) == [
        ("capture", [("group1", ("point1", "point1")), ("group2", ("point4", "point4"))]),
        ("medium", [("group1", ("point1", "point2")), ("group2", ("point4", "point5"))]),
        ("sensitive", [("group1", ("point1", "point3")), ("group2", ("point4", "point6"))]),
    ]
    c.ds_dict["TranslationStage1"] = "delay"
    with pytest.raises(ValueError, match="Pointing 1 only"):
        c._point_stages(cfg)


@pytest.mark.parametrize('coarse_reached', [False, True])
def test_worker_never_tightens_stage_before_both_actual_coarse_targets_pass(coarse_reached):
    c = object.__new__(DS_LaserPointing)
    c.ds_dict = {"Camera": "camera", "MainLaserDiaphragm1": "dm"}
    c.devices = {"camera": SimpleNamespace(isgrabbing=True)}
    c.controller_rules = {f"point{i}": {} for i in range(1, 7)}
    c.pid_groups = {"group1": ("point1", "point3"), "group2": ("point4", "point6")}
    c._search_stop, c._search_pause = Event(), Event()
    c._search_progress, c._search_initial_state, c._search_history = {}, {}, []
    c._search_session_id = "software-only-capture"
    c._active_point = ""
    c._prepare_search_axes = lambda _: None
    c._validate_camera_verified_roles = lambda *_: None
    c._prepare_source_aperture = lambda _: None
    c._capture_alignment_state = lambda: {"actuators": {}, "optics": {}}
    c._fresh_camera_values = lambda *_: {"width": 192, "height": 192}
    c._fresh_position_and_state = lambda _: (15., "ON")
    c._device_for_role = lambda _: "dm"
    c._apply_point = lambda *_: None
    c._raise_if_cancelled = lambda: None
    c._record_alignment_event = lambda *_args, **_kw: None
    calls = []
    c._prepare_capture_interval = lambda group, pair, _cfg, stage: calls.append((stage, group, pair))
    motor_steps = []

    def optimise(group, pair, stage, cycle, step, config, origins):
        motor_steps.append((stage, step))
        return {}

    c._optimise_group = optimise
    stage_schedules = {"capture": [15., 10., 5.], "medium": [8., 5., 2.], "sensitive": [2., 1.]}

    def verify(pairs, _cfg):
        stage, step = motor_steps[-1]
        return [{"group": group, "point": pair[-1], "roundness_error_pct": 1.,
                 "capture_target_reached": step == stage_schedules[stage][-1]
                 and (coarse_reached or stage != "capture")}
                for group, pair in pairs]
    c._verify_search_pairs = verify
    candidates, accepted = [], []
    c._store_pending_reference = candidates.append
    c._accept_pending_alignment_reference = lambda value: accepted.append(value) or 4
    c.error = lambda error: pytest.fail(error)
    cfg = c._normalise_search_config({"mode": "capture_staged", "step_schedule": [1.],
                                      "stage_step_schedules": stage_schedules, "max_cycles": 1})
    c._automatic_search_worker(cfg)
    stages = stage_schedules if coarse_reached else ("capture",)
    assert motor_steps == [(stage, step) for stage in stages for step in stage_schedules[stage]
                           for _ in c.pid_groups]
    assert [stage for stage, _group, _pair in calls] == [stage for stage, _ in motor_steps]
    assert candidates[0]["converged"] == coarse_reached
    assert bool(accepted) == coarse_reached


def test_new_optical_context_preserves_but_does_not_reuse_old_adaptive_model():
    c = object.__new__(DS_LaserPointing)
    c.ds_dict = {"Camera": "Cam1"}
    old_key = c._adaptive_model_key('group1', 'point3')
    c._adaptive_search_model = {old_key: {"safe_step": .125}}
    cfg = c._normalise_search_config({})
    assert c._adaptive_step_limit('group1', 'point3', 10, cfg) == .125
    c._search_context_id = 'new-roi-and-dm'
    assert c._adaptive_step_limit('group1', 'point3', 10, cfg) == 10
    assert c._adaptive_search_model[old_key] == {"safe_step": .125}
