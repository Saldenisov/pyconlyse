"""Adaptive laser pointing statistics, independent of Tango, motion and persistence."""

from typing import Dict


def direction_order(model, actuator_roles):
    """Rank the four cardinal probes, preserving their original order for ties."""
    directions = [
        (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)
    ]
    axes = model.get("axes", {})

    def learned_value(direction):
        axis = 0 if direction[0] else 1
        sign = "positive" if direction[axis] > 0 else "negative"
        statistics = axes.get(str(actuator_roles[axis]), {}).get(sign, {})
        return float(statistics.get("mean_improvement_per_step", 0.0))

    return sorted(directions, key=learned_value, reverse=True)


def update_running_mean(statistics: Dict, name: str, value: float) -> None:
    count_name = f"{name}_samples"
    count = int(statistics.get(count_name, 0)) + 1
    old_mean = float(statistics.get(name, 0.0))
    statistics[name] = old_mean + (float(value) - old_mean) / count
    statistics[count_name] = count


def update_probe_statistics(
    model, *, actuator_roles, deltas, displacement, visible, maximum_step,
    score_before, score_after, config, update_mean=update_running_mean,
):
    """Update directional evidence and return a step capped by the device limit."""
    minimum_step = float(config.get("adaptive_min_step", 0.125))
    safe_step = min(
        maximum_step,
        float(model.get("safe_step", maximum_step)),
    )
    improvement = None
    if score_before is not None and score_after is not None:
        improvement = float(score_before) - float(score_after)

    for role, delta in zip(actuator_roles, deltas):
        if abs(delta) <= 1.0e-12:
            continue
        direction = "positive" if delta > 0 else "negative"
        statistics = model["axes"].setdefault(str(role), {}).setdefault(
            direction,
            {"probes": 0, "visible_probes": 0, "lost_beam_probes": 0},
        )
        statistics["probes"] += 1
        if visible:
            statistics["visible_probes"] += 1
        else:
            statistics["lost_beam_probes"] += 1
        if improvement is not None:
            update_mean(
                statistics,
                "mean_improvement_per_step",
                improvement / abs(delta),
            )

    if not visible:
        model["failed_visibility_probes"] = int(
            model.get("failed_visibility_probes", 0)
        ) + 1
        safe_step = max(
            minimum_step,
            min(safe_step, displacement)
            * float(config.get("adaptive_backoff", 0.5)),
        )
    else:
        model["successful_probes"] = int(
            model.get("successful_probes", 0)
        ) + 1
        threshold = float(config.get("minimum_improvement_px", 0.1))
        # Back off only on visibility loss. A worse visible score is handled
        # by the search and must leave the persistent step unchanged.
        if improvement is not None and improvement >= threshold:
            safe_step = min(
                maximum_step,
                max(safe_step, displacement)
                * float(config.get("adaptive_growth", 1.15)),
            )
    return min(maximum_step, safe_step), improvement
