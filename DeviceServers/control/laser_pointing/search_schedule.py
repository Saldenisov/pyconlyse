"""Optical point ordering, motor-step schedules and verified pass decisions.

The worker supplies the registered layout and measured results. Scheduling
neither accesses devices nor owns cancellation, motion or recovery.
"""

from dataclasses import dataclass, field

from .alignment_quality import alignment_pass_improved
from .automatic_search import optical_point_group
from .search_configuration import CAPTURE_SEARCH_MODES


def point_stages(
    config,
    pid_groups,
    rules,
    devices,
    *,
    less_sensitive_point,
    actuator_roles_for_group,
):
    """Select and validate the point pairs before any axes are prepared."""
    sensitive_pairs = []
    for group_name, pair in pid_groups.items():
        if len(pair) != 2:
            raise ValueError(f"{group_name} must contain exactly two points")
        sensitive_pairs.append((group_name, tuple(pair)))

    custom_pairs = config["point_pairs"]
    if custom_pairs:
        sensitive_pairs = []
        for group_name, pair in custom_pairs.items():
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError(f"point_pairs[{group_name!r}] must have two points")
            sensitive_pairs.append((group_name, tuple(pair)))

    selected = set(config["groups"])
    if selected:
        sensitive_pairs = [item for item in sensitive_pairs if item[0] in selected]
        missing = selected.difference(name for name, _pair in sensitive_pairs)
        if missing:
            raise ValueError(f"unknown search groups: {sorted(missing)}")
    if not sensitive_pairs:
        raise ValueError("no automatic-search groups are configured")

    if custom_pairs:
        for _group_name, pair in sensitive_pairs:
            for point in pair:
                if point not in rules:
                    raise ValueError(f"unknown controller point {point!r}")
        return [("custom", sensitive_pairs)]

    medium_pairs = [
        (group_name, (pair[0], less_sensitive_point(pair[1])))
        for group_name, pair in sensitive_pairs
    ]
    for _group_name, pair in medium_pairs + sensitive_pairs:
        for point in pair:
            if point not in rules:
                raise ValueError(f"unknown controller point {point!r}")

    if config["mode"] in CAPTURE_SEARCH_MODES:
        if any(str(role).lower().startswith("translationstage") for role in devices):
            raise ValueError(
                "coarse iris capture is available for Laser Pointing 1 only"
            )
        if config["mode"] == "source_staged":
            sensitive_pairs.sort(key=lambda item: optical_point_group(item[1][-1]))
            if [optical_point_group(pair[-1]) for _, pair in sensitive_pairs] != [1, 2]:
                raise ValueError(
                    "source_staged requires both Pointing 1 diaphragm groups"
                )
            for index, (group, pair) in enumerate(sensitive_pairs, start=1):
                expected_axes = {f"ActuatorX{index}", f"ActuatorY{index}"}
                if (
                    optical_point_group(pair[0]) != index
                    or set(actuator_roles_for_group(group)) != expected_axes
                ):
                    raise ValueError(
                        f"source_staged requires D{index} paired with M{index}"
                    )
            required = (
                "MainLaserDiaphragm1",
                "CrimpingDiaphragm1",
                "CrimpingDiaphragm2",
                "Shutter1",
            )
            if any(role not in devices for role in required) or len(
                {devices[role] for role in required}
            ) != len(required):
                raise ValueError(
                    "source_staged requires distinct registered "
                    "DM, D1, D2, and S1 devices"
                )
            medium_pairs.sort(key=lambda item: optical_point_group(item[1][-1]))
            for _, points in medium_pairs + sensitive_pairs:
                for point in points:
                    if float(rules[point].get("Shutter1", 0.0)) != -1.0:
                        raise ValueError(f"source_staged requires S1 raised at {point}")
        coarse_pairs = [(group, (pair[0], pair[0])) for group, pair in sensitive_pairs]
        if config["mode"] == "source_staged":
            return [
                ("coarse_check", coarse_pairs),
                ("capture", coarse_pairs),
                ("medium", medium_pairs),
                ("sensitive", sensitive_pairs),
            ]
        return [
            ("capture", coarse_pairs),
            ("medium", medium_pairs),
            ("sensitive", sensitive_pairs),
        ]
    if config["mode"] == "medium":
        return [("medium", medium_pairs)]
    if config["mode"] == "staged":
        return [("medium", medium_pairs), ("sensitive", sensitive_pairs)]
    return [("sensitive", sensitive_pairs)]


@dataclass(frozen=True)
class StageSchedule:
    """Stages sharing one verification and stagnation budget."""

    stages: list
    index: int
    final: bool
    capture_mode: bool
    source_staged: bool

    @property
    def name(self):
        return self.stages[0][0]

    def effective_config(self, base_config, coupled_fast_alignment):
        config = base_config
        overrides = config.get("stage_step_schedules", {})
        if config.get("mode") == "capture_staged" and self.name in overrides:
            schedule = overrides[self.name]
            config = {
                **base_config,
                "step_schedule": schedule,
                "initial_step": schedule[0],
                "minimum_step": schedule[-1],
            }
        elif self.capture_mode and config.get("fast_alignment"):
            schedule = base_config["step_schedule"]
            # The first two source openings share the coarse motor limit.
            cap_index = {
                "coarse_check": 0,
                "capture": 0,
                "medium": 1,
                "sensitive": 2,
            }.get(self.name, self.index - int(self.source_staged))
            cap = schedule[min(max(cap_index, 0), len(schedule) - 1)]
            config = {**base_config, "step_schedule": [cap]}
        if self.source_staged and self.index == 0:
            config = {**config, "centering_tolerance_px": 10.0}
        if self.source_staged or coupled_fast_alignment(config):
            preliminary = (
                self.name != "sensitive"
                if self.name in ("coarse_check", "capture", "medium", "sensitive")
                else not self.final
            )
            config = {**config, "_allow_aperture_clearance": preliminary}
        return config

    def converged(self, verification, config):
        if not verification:
            return False
        if config.get("alignment_objective") == "centering":
            passed = all(item["centering_passed"] for item in verification)
        else:
            passed = all(
                item["roundness_error_pct"] <= config["roundness_tolerance_pct"]
                for item in verification
            )
        # Preliminary DM stages verify the measured clipping edge. The final
        # stage also requires each nominal aperture target to be reached.
        return passed and (
            (self.source_staged and not self.final)
            or all(item.get("capture_target_reached", True) for item in verification)
        )


def stage_schedules(stages, *, capture_mode, source_staged):
    """Ordinary staged searches reverify only after all planes have run."""
    batches = [[stage] for stage in stages] if capture_mode else [stages]
    for index, batch in enumerate(batches):
        yield StageSchedule(
            batch, index, index == len(batches) - 1, capture_mode, source_staged
        )


def motor_passes(config):
    for cycle in range(1, config["max_cycles"] + 1):
        for motor_step in config["step_schedule"]:
            yield cycle, motor_step


@dataclass
class PassProgress:
    """Count verified, nonconverged passes against one stage's best reference."""

    config: dict
    completed: int = 0
    stagnant: int = 0
    reference: list = field(default_factory=list)

    @property
    def stopped(self):
        return self.stagnant >= self.config["stagnation_pass_limit"]

    def record(self, verification):
        self.completed += 1
        if alignment_pass_improved(self.reference, verification, self.config):
            self.reference = verification
            self.stagnant = 0
        else:
            self.stagnant += 1
        centering = self.config["alignment_objective"] == "centering"
        metric = "centering_worst_px" if centering else "roundness_error_pct"
        unit = "px" if centering else "pct"
        verification_error = max(item[metric] for item in verification)
        reference_error = max(item[metric] for item in self.reference)
        return {
            "completed_passes": self.completed,
            "stagnant_passes": self.stagnant,
            "stagnation_pass_limit": self.config["stagnation_pass_limit"],
            "verification_metric": metric,
            f"verification_error_{unit}": verification_error,
            f"best_verification_error_{unit}": reference_error,
            "plateau_reference_error": reference_error,
        }
