"""Default settings and validation for automatic Laser Pointing alignment."""

import json
from math import isfinite
from typing import Dict

from .alignment_quality import finite_nonnegative
from .automatic_search import SearchParameters


SOURCE_ALIGNMENT_STEPS_PCT = (20.0, 9.0, 9.0, 9.0)

CAPTURE_SEARCH_MODES = ("capture_staged", "source_staged")
CAPTURE_STAGE_NAMES = ("capture", "medium", "sensitive")

DEFAULT_SEARCH_CONFIG = {
    # Staged, explicit opt-in: existing deployed defaults remain unchanged.
    "alignment_objective": "roundness",
    # Explicit opt-in only. Physical response calibration has not been verified.
    "centering_strategy": "pattern",
    "centre_model": "gaussian_2d",
    "shape_metric": "none",
    "symmetry_minimum_improvement_pct": 0.0,
    "response_probe_step": 1.0,
    "response_maximum_condition": 50.0,
    "centering_tolerance_px": 1.0,
    "centering_minimum_improvement_px": 0.1,
    "measurement_repetitions": 3,
    "fast_alignment": False,
    "response_measurement_noise_px": 0.5,
    "confirmation_noise_multiplier": 2.0,
    "ellipticity_tolerance_pct": 7.0,
    "centering_check_aperture_pair": True,
    # Set once at search startup, then preserve through numbered point changes.
    # None retains the operator's current source-aperture setting.
    "source_aperture_role": "MainLaserDiaphragm1",
    "source_aperture_target_pct": None,
    "mode": "sensitive",
    "initial_step": 10.0,
    "minimum_step": 2.0,
    "step_schedule": [10.0, 6.0, 2.0],
    "stage_step_schedules": {},
    "radius": 30.0,
    "tolerance_px": 2.0,
    "roundness_tolerance_pct": 7.0,
    "minimum_improvement_px": 0.1,
    "unchanged_response_tolerance_px": 0.25,
    "probe_repetitions": 3,
    "max_evaluations": 16,
    "max_cycles": 2,
    "samples": 3,
    "invalid_frame_retries": 5,
    "sample_interval_s": 0.2,
    "camera_frame_wait_s": 0.25,
    "motion_timeout_s": 180.0,
    "motion_poll_s": 0.2,
    "position_tolerance": 0.05,
    "position_stable_reads": 2,
    "groups": [],
    "point_pairs": {},
    "camera_verified_roles": [],
    "restore_point": "",
    "adaptive_learning": True,
    "adaptive_min_step": 0.125,
    "adaptive_backoff": 0.5,
    "adaptive_growth": 1.15,
    "point_step_limits": {},
    "point_probe_repetitions": {},
    "aperture_sweep_enabled": True,
    "aperture_sweep_positions": 4,
    "aperture_cycle_count": 2,
    "aperture_samples": 1,
    "aperture_drift_weight": 0.5,
    "group_plateau_probe_limit": 5,
    "group_plateau_min_improvement_pct": 5.0,
    "stagnation_pass_limit": 4,
    "stagnation_min_improvement_pct": 5.0,
}


def normalise_search_config(value) -> Dict:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("automatic search configuration must be a JSON object")
    config = dict(DEFAULT_SEARCH_CONFIG)
    config.update(value)

    mode = str(config["mode"]).lower().strip()
    if mode not in ("medium", "sensitive", "staged", *CAPTURE_SEARCH_MODES):
        raise ValueError("mode must be medium, sensitive, staged, capture_staged, or source_staged")
    config["mode"] = mode
    if mode == "source_staged":
        if config["source_aperture_target_pct"] is not None or config["restore_point"]:
            raise ValueError("source_staged sets its own DM steps and retains the final optical state")
        if config["point_pairs"] or config["source_aperture_role"] != "MainLaserDiaphragm1":
            raise ValueError("source_staged requires the registered Pointing 1 points and main diaphragm")
        config.update(alignment_objective="centering", centering_strategy="learned_response",
                      centering_check_aperture_pair=True, fast_alignment=True,
                      centre_model="gaussian_2d")
    if config["centre_model"] not in ("gaussian_2d", "gaussian_radial"):
        raise ValueError("centre_model must be gaussian_2d or gaussian_radial")
    if not isinstance(config["fast_alignment"], bool):
        raise ValueError("fast_alignment must be boolean")
    config["response_measurement_noise_px"] = finite_nonnegative(
        config["response_measurement_noise_px"], "response_measurement_noise_px")

    config["alignment_objective"] = str(config["alignment_objective"]).strip().lower()
    if config["alignment_objective"] not in ("roundness", "centering"):
        raise ValueError("alignment_objective must be roundness or centering")
    for name in ("centering_tolerance_px", "centering_minimum_improvement_px",
                 "confirmation_noise_multiplier", "ellipticity_tolerance_pct"):
        config[name] = finite_nonnegative(config[name], name)
    repeats = config["measurement_repetitions"]
    if isinstance(repeats, bool) or int(repeats) != float(repeats) or not 3 <= int(repeats) <= 5:
        raise ValueError("measurement_repetitions must be an integer between 3 and 5")
    config["measurement_repetitions"] = int(repeats)
    if not isinstance(config["centering_check_aperture_pair"], bool):
        raise ValueError("centering_check_aperture_pair must be boolean")
    source_role = str(config["source_aperture_role"]).strip()
    if not source_role.lower().startswith("mainlaserdiaphragm"):
        raise ValueError("source_aperture_role must name a main laser diaphragm")
    config["source_aperture_role"] = source_role
    source_target = config["source_aperture_target_pct"]
    if source_target is not None:
        if isinstance(source_target, bool):
            raise ValueError("source_aperture_target_pct must be between 0 and 100 (excluding 0)")
        source_target = float(source_target)
        if not isfinite(source_target) or not 0 < source_target <= 100:
            raise ValueError("source_aperture_target_pct must be between 0 and 100 (excluding 0)")
        config["source_aperture_target_pct"] = source_target

    strategy = str(config["centering_strategy"]).strip().lower()
    if strategy not in ("pattern", "learned_response"):
        raise ValueError("centering_strategy must be pattern or learned_response")
    if strategy == "learned_response" and config["alignment_objective"] != "centering":
        raise ValueError("learned_response requires centering objective")
    if strategy == "learned_response" and mode in ("medium", "sensitive", "staged"):
        config.update(fast_alignment=True, centering_check_aperture_pair=True, centre_model="gaussian_2d")
    config["centering_strategy"] = strategy
    if config['shape_metric'] not in ('none','elliptical_intensity'):
        raise ValueError('shape_metric must be none or elliptical_intensity')
    config['symmetry_minimum_improvement_pct'] = finite_nonnegative(
        config['symmetry_minimum_improvement_pct'], 'symmetry_minimum_improvement_pct')
    if config['shape_metric'] == 'elliptical_intensity':
        if strategy != 'learned_response' or config['alignment_objective'] != 'centering':
            raise ValueError('elliptical_intensity requires learned Gaussian centering')
        config.update(fast_alignment=True,centre_model='gaussian_2d',centering_check_aperture_pair=True)
    for name in ("response_probe_step", "response_maximum_condition"):
        if isinstance(config[name], bool) or not isfinite(float(config[name])) or float(config[name]) <= 0:
            raise ValueError(f"{name} must be positive and finite")
        config[name] = float(config[name])
    for name in (
        "initial_step",
        "minimum_step",
        "radius",
        "tolerance_px",
        "roundness_tolerance_pct",
        "minimum_improvement_px",
        "unchanged_response_tolerance_px",
        "sample_interval_s",
        "camera_frame_wait_s",
        "motion_timeout_s",
        "motion_poll_s",
        "position_tolerance",
        "adaptive_min_step",
        "adaptive_backoff",
        "adaptive_growth",
        "aperture_drift_weight",
        "group_plateau_min_improvement_pct",
        "stagnation_min_improvement_pct",
    ):
        config[name] = float(config[name])
    for name in (
        "probe_repetitions",
        "max_evaluations",
        "max_cycles",
        "samples",
        "invalid_frame_retries",
        "position_stable_reads",
        "aperture_sweep_positions",
        "aperture_cycle_count",
        "aperture_samples",
        "group_plateau_probe_limit",
        "stagnation_pass_limit",
    ):
        config[name] = int(config[name])

    if not isinstance(config["step_schedule"], (list, tuple)):
        raise ValueError("step_schedule must be a JSON list")
    config["step_schedule"] = [float(step) for step in config["step_schedule"]]
    if not config["step_schedule"]:
        raise ValueError("step_schedule cannot be empty")
    config["initial_step"] = config["step_schedule"][0]
    config["minimum_step"] = config["step_schedule"][-1]

    stage_schedules = config["stage_step_schedules"]
    if not isinstance(stage_schedules, dict) or set(stage_schedules).difference(CAPTURE_STAGE_NAMES):
        raise ValueError("stage_step_schedules must map capture, medium, or sensitive to step lists")
    config["stage_step_schedules"] = {}
    for stage, steps in stage_schedules.items():
        if not isinstance(steps, (list, tuple)) or not steps:
            raise ValueError(f"{stage} steps must be a non-empty list")
        if any(isinstance(step, bool) or not 0.1 <= float(step) <= 50 for step in steps):
            raise ValueError(f"{stage} steps must be between 0.1 and 50")
        schedule = [float(step) for step in steps]
        if any(later >= earlier for earlier, later in zip(schedule, schedule[1:])):
            raise ValueError(f"{stage} steps must be strictly decreasing")
        config["stage_step_schedules"][stage] = schedule

    SearchParameters(
        initial_step=config["initial_step"],
        minimum_step=config["minimum_step"],
        tolerance_px=config["roundness_tolerance_pct"],
        max_evaluations=config["max_evaluations"],
        minimum_improvement_px=config["minimum_improvement_px"],
        step_schedule=tuple(config["step_schedule"]),
        probe_repetitions=config["probe_repetitions"],
        unchanged_response_tolerance_px=config[
            "unchanged_response_tolerance_px"
        ],
    ).validate()
    if config["radius"] <= 0:
        raise ValueError("radius must be positive")
    if config["max_cycles"] < 1:
        raise ValueError("max_cycles must be at least 1")
    if config["samples"] < 1 or config["samples"] > 5:
        raise ValueError("samples must be between 1 and 5")
    if config['shape_metric'] == 'elliptical_intensity' and config['samples'] < 3:
        raise ValueError('elliptical_intensity requires at least three fresh samples')
    if config["invalid_frame_retries"] < 0:
        raise ValueError("invalid_frame_retries cannot be negative")
    if config["sample_interval_s"] < 0 or config["camera_frame_wait_s"] < 0:
        raise ValueError("camera measurement times cannot be negative")
    if config["motion_timeout_s"] <= 0 or config["motion_poll_s"] <= 0:
        raise ValueError("motion timeout and poll interval must be positive")
    if config["position_tolerance"] < 0:
        raise ValueError("position_tolerance cannot be negative")
    if config["position_stable_reads"] < 1:
        raise ValueError("position_stable_reads must be at least 1")
    if not isinstance(config["groups"], list):
        raise ValueError("groups must be a JSON list")
    if not isinstance(config["point_pairs"], dict):
        raise ValueError("point_pairs must be a JSON object")
    config["adaptive_learning"] = bool(config["adaptive_learning"])
    config["aperture_sweep_enabled"] = bool(
        config["aperture_sweep_enabled"]
    )
    if config["adaptive_min_step"] <= 0:
        raise ValueError("adaptive_min_step must be positive")
    if not 0 < config["adaptive_backoff"] < 1:
        raise ValueError("adaptive_backoff must be between zero and one")
    if config["adaptive_growth"] < 1:
        raise ValueError("adaptive_growth must be at least one")
    if not isinstance(config["point_step_limits"], dict):
        raise ValueError("point_step_limits must be a JSON object")
    config["point_step_limits"] = {
        str(point).strip().lower(): float(limit)
        for point, limit in config["point_step_limits"].items()
    }
    if any(limit <= 0 for limit in config["point_step_limits"].values()):
        raise ValueError("point_step_limits values must be positive")
    if not isinstance(config["point_probe_repetitions"], dict):
        raise ValueError("point_probe_repetitions must be a JSON object")
    config["point_probe_repetitions"] = {
        str(point).strip().lower(): int(repetitions)
        for point, repetitions in config["point_probe_repetitions"].items()
    }
    if any(
        repetitions < 1
        for repetitions in config["point_probe_repetitions"].values()
    ):
        raise ValueError(
            "point_probe_repetitions values must be at least one"
        )
    if config["aperture_sweep_positions"] < 2:
        raise ValueError("aperture_sweep_positions must be at least two")
    if config["aperture_cycle_count"] < 1:
        raise ValueError("aperture_cycle_count must be at least one")
    if not 1 <= config["aperture_samples"] <= 3:
        raise ValueError("aperture_samples must be between one and three")
    if config["aperture_drift_weight"] < 0:
        raise ValueError("aperture_drift_weight cannot be negative")
    if config["group_plateau_probe_limit"] < 1:
        raise ValueError("group_plateau_probe_limit must be at least one")
    if config["group_plateau_min_improvement_pct"] < 0:
        raise ValueError(
            "group_plateau_min_improvement_pct cannot be negative"
        )
    if config["stagnation_pass_limit"] < 2:
        raise ValueError("stagnation_pass_limit must be at least two")
    if config["stagnation_min_improvement_pct"] < 0:
        raise ValueError(
            "stagnation_min_improvement_pct cannot be negative"
        )
    # Flippers are not part of optical-point application, so legacy
    # camera-verified flipper entries from the Tango database are ignored.
    config["camera_verified_roles"] = []
    config["restore_point"] = str(config["restore_point"]).strip()
    return config
