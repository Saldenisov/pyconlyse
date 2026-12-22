"""Score observed beam shapes and build search records without accessing devices."""

from dataclasses import dataclass

import numpy as np

from .alignment_quality import centering_verification, median_aperture_delta


@dataclass(frozen=True)
class AlignmentStage:
    group: str
    points: tuple
    stage: str
    cycle: int
    step: float

    def centering_observation(self, record, config, *, index, elapsed_s, group_index, learned_mode):
        shapes = record["measurements"]
        last = shapes[-1]
        observation = {
            "index": index, "elapsed_s": elapsed_s, "group": self.group, "actuator_group": group_index,
            "stage": self.stage, "cycle": self.cycle, "motor_step": self.step,
            "points": list(self.points), "measured_point": self.points[-1],
            "actuator_position": list(record["position"]),
            "centering_error_px": record["quality"]["median"],
            "ellipticity_error_pct": float(np.median([s["ellipticity_error_pct"] for s in shapes])),
            "roundness_error_pct": float(np.median([s["roundness_error_pct"] for s in shapes])),
            "score_metric": "centering_error_px", "confirmed": record["confirmed"],
            "fast_alignment": config.get("fast_alignment", False),
            "confirmation": {k: v for k, v in record.items() if k not in ("measurements", "position")},
        }
        if learned_mode:
            observation.update(
                strategy="learned_response", proposal_kind=record.get("proposal_kind"),
                residual_px=list(last["residual_px"]), delta_px=list(last["residual_px"]),
                achieved_displacement=record.get("achieved_displacement"), prediction=record.get("prediction"),
                message=("Learning the local mirror response" if record.get("proposal_kind") == "calibration_probe"
                         else "Checking a learned correction against fresh open/closed images"),
            )
        else:
            delta = median_aperture_delta(shapes)
            if delta is not None:
                observation["delta_px"] = delta
        if config.get("shape_metric") == "elliptical_intensity":
            observation.update(
                symmetry_error_pct=last.get("symmetry_error_pct"),
                opposite_asymmetry_pct=last.get("opposite_asymmetry_pct"),
                dim_side_xy_pct=(last.get("intensity_symmetry") or {}).get("dim_side_xy_pct"),
                gaussian_open_centre_px=last.get("gaussian_open_centre_px"),
                gaussian_closed_centre_px=last.get("gaussian_closed_centre_px"),
                symmetry_decision_reason=record.get("decision_reason"),
                objective_metric=record.get("objective_metric", "centering_error_px"),
            )
        return observation

    def centering_result(self, result, evidence, config, *, start, origin, learned_mode, shape_main, coupled_rechecks):
        quality = centering_verification(evidence["measurements"], config["centering_tolerance_px"],
                                         config["ellipticity_tolerance_pct"],
                                         minimum_repetitions=1 if config.get("fast_alignment") else 3)
        if config.get("fast_alignment"):
            quality["centering_repeatability"]["scatter"] = None
            quality["verification_mode"] = "single_open_closed_pair"
        summary = {
            "group": self.group, "stage": self.stage, "cycle": self.cycle,
            "points": list(self.points), "start_position": list(start),
            "best_position": list(result.best_position), "search_origin": list(origin),
            "best_centering_error_px": result.best_score, "score_metric": "centering_error_px",
            "evaluations": result.evaluations, "reason": result.reason,
            "measurement_count": evidence["measurement_count"], "quality": quality,
        }
        if learned_mode:
            summary.update(strategy="learned_response", response_model=evidence["response_model"],
                           local_recalibrations=evidence["local_recalibrations"])
        if coupled_rechecks:
            summary["coupled_rechecks"] = coupled_rechecks
        if shape_main:
            summary.update(score_metric="symmetry_error_pct", best_symmetry_error_pct=result.best_score,
                           best_centering_error_px=evidence["measurements"][-1]["centering_error_px"],
                           symmetry_status=evidence["symmetry_status"], tested_step_native=evidence["tested_step_native"])
        return summary

    def contour_result(self, result, *, start, origin, position, score, requested_step):
        return {
            "cycle": self.cycle, "stage": self.stage, "group": self.group,
            "motor_step": self.step, "requested_motor_step": requested_step, "points": list(self.points),
            "start_position": list(start), "search_origin": list(origin), "best_position": list(position),
            "best_roundness_error_pct": score, "best_error_px": score,
            "evaluations": result.evaluations, "reason": result.reason,
        }


@dataclass(frozen=True)
class ContourMeasurement:
    reference: tuple
    test: tuple
    reference_shape: dict
    shape: dict

    @property
    def delta(self):
        return [self.reference[0] - self.test[0], self.reference[1] - self.test[1]]

    @property
    def score(self):
        """Absolute camera position and baseline displacement are diagnostics only."""
        return self.shape["roundness_error_pct"]

    @property
    def signature(self):
        return (self.test[0], self.test[1], self.shape["roundness_pct"], self.shape.get("contour_centre_drift_px", 0.0))

    def improved(self, best_score, minimum):
        return self.score < best_score - minimum

    def _fields(self, stage, requested_step, position):
        # Older clients expect error_px even though the contour score is a percentage.
        return {
            "stage": stage.stage, "group": stage.group, "motor_step": stage.step,
            "requested_motor_step": requested_step, "points": list(stage.points),
            "measured_point": stage.points[-1], "actuator_position": list(position), "delta_px": self.delta,
            "reference_roundness_pct": self.reference_shape["roundness_pct"],
            "test_roundness_pct": self.shape["roundness_pct"], "roundness_error_pct": self.score,
            "score_metric": "contour_symmetry_error_pct", "error_px": self.score,
        }

    def progress(self, stage, requested_step, position):
        return {"phase": "measuring", "cycle": stage.cycle, **self._fields(stage, requested_step, position),
                "reference_centroid": list(self.reference), "test_centroid": list(self.test), "beam_shape": self.shape}

    def observation(self, stage, requested_step, position, *, index, elapsed_s, group_index):
        return {"index": index, "elapsed_s": elapsed_s, "diaphragm": group_index, "actuator_group": group_index,
                **self._fields(stage, requested_step, position)}


def retain_best(result, previous):
    """Keep the previous candidate on ties, including across search cycles."""
    score = float(result.best_score)
    if previous is None or score < previous["score"]:
        return {"position": tuple(result.best_position), "score": score}
    return previous
