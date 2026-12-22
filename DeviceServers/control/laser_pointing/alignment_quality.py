"""Hardware-free centering diagnostics and repeat-measurement decisions.

Ellipticity describes shape; it is deliberately not a centering penalty.
The repeatability guard is a robust scatter rule, not a confidence interval.
"""

from math import isfinite

import numpy as np


def finite_nonnegative(value, name):
    value = float(value)
    if not isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")
    return value


def alignment_pass_improved(reference, candidate, config):
    """Detect progress against a verified pass through both optical planes."""
    if not reference:
        return True
    planes = {item['group']: item for item in reference}
    if set(planes) != {item['group'] for item in candidate}:
        raise ValueError('Alignment passes must verify the same mirror groups')

    centering = config['alignment_objective'] == 'centering'
    metric = 'centering_worst_px' if centering else 'roundness_error_pct'
    minimum = config['centering_minimum_improvement_px' if centering else 'stagnation_min_improvement_pct']
    noise_multiplier = config['confirmation_noise_multiplier']
    meaningful = False
    for current in candidate:
        previous = planes[current['group']]
        centre_noise = max(float(item.get('measurement_noise_floor_px') or 0.) for item in (previous, current))
        floor = max(minimum, noise_multiplier * centre_noise) if centering else minimum
        gain = finite_nonnegative(previous[metric], metric) - finite_nonnegative(current[metric], metric)
        if gain < -floor:
            return False
        meaningful |= gain > floor

        if centering and all(item.get('centering_passed') and item.get('symmetry_valid') for item in (previous, current)):
            shape = 'symmetry_error_pct'
            shape_noise = max(float(item.get('symmetry_pulse_scatter_pct') or 0.) for item in (previous, current))
            shape_floor = max(config['symmetry_minimum_improvement_pct'], noise_multiplier * shape_noise)
            shape_gain = finite_nonnegative(previous[shape], shape) - finite_nonnegative(current[shape], shape)
            if shape_gain < -shape_floor:
                return False
            meaningful |= shape_gain > shape_floor
    return meaningful


def contour_centering(contours):
    """Use independently fitted ellipse centers, without forcing circularity."""
    centres = np.asarray([c["ellipse_centre"] for c in contours], dtype=float)
    if centres.ndim != 2 or centres.shape[1] != 2 or len(centres) < 3:
        raise ValueError("at least three ellipse centers are required")
    if not np.isfinite(centres).all():
        raise ValueError("ellipse centers must be finite")
    common = np.median(centres, axis=0)
    distances = np.linalg.norm(centres - common, axis=1)
    return {
        "alignment_centroid": common.tolist(),
        "centering_error_px": float(np.sqrt(np.mean(distances ** 2))),
        "centering_max_offset_px": float(np.max(distances)),
        "centering_contour_count": len(centres),
        "centering_method": "ellipse_centres_rms",
    }


def score_summary(scores):
    values = np.asarray(scores, dtype=float)
    if values.ndim != 1 or not len(values) or not np.isfinite(values).all() or np.any(values < 0):
        raise ValueError("scores must be a nonempty finite non-negative sequence")
    median = float(np.median(values))
    return {
        "scores": values.tolist(), "count": len(values), "median": median,
        "scatter": float(1.4826 * np.median(np.abs(values - median))),
        "maximum": float(np.max(values)),
    }


def median_aperture_delta(measurements):
    """Return the signed median of measured open-to-closed image shifts."""
    deltas = [m.get("delta_px") for m in measurements]
    if not deltas or any(not isinstance(delta, (list, tuple)) or len(delta) != 2 for delta in deltas):
        return None
    values = np.asarray(deltas, dtype=float)
    if values.shape != (len(deltas), 2) or not np.isfinite(values).all():
        return None
    return np.median(values, axis=0).tolist()


def confirm_improvement(reference, candidate, minimum_improvement=0.1, noise_multiplier=2.0):
    """Reject isolated lucky measurements and gains smaller than repeat scatter."""
    if len(reference) < 3 or len(candidate) < 3:
        raise ValueError("confirmation requires at least three independent measurements per position")
    minimum = finite_nonnegative(minimum_improvement, "minimum improvement")
    multiplier = finite_nonnegative(noise_multiplier, "noise multiplier")
    ref, cand = score_summary(reference), score_summary(candidate)
    required = max(minimum, multiplier * max(ref["scatter"], cand["scatter"]))
    gain = ref["median"] - cand["median"]
    votes = sum(value < ref["median"] - minimum for value in cand["scores"])
    accepted = bool(gain > required and votes >= (2 * len(candidate) + 2) // 3
                    and cand["maximum"] < ref["maximum"])
    return {
        "accepted": accepted, "reference": ref, "candidate": cand,
        "improvement_px": gain, "required_improvement_px": required,
        "confirming_measurements": votes,
    }


def centering_verification(measurements, tolerance_px, ellipticity_tolerance_pct=7.0, *, minimum_repetitions=3):
    """Every repeat must satisfy centering; ellipse shape is a separate result."""
    if minimum_repetitions not in (1, 3):
        raise ValueError("minimum_repetitions must be 1 or 3")
    if len(measurements) < minimum_repetitions:
        raise ValueError(f"verification requires at least {minimum_repetitions} independent measurements")
    tolerance = finite_nonnegative(tolerance_px, "centering tolerance")
    ellipse_tolerance = finite_nonnegative(ellipticity_tolerance_pct, "ellipticity tolerance")
    scores = [finite_nonnegative(m["centering_error_px"], "centering error") for m in measurements]
    ellipses = [finite_nonnegative(m["ellipticity_error_pct"], "ellipticity error") for m in measurements]
    result = {
        "centering_passed": all(value <= tolerance for value in scores),
        "centering_error_px": float(np.median(scores)),
        "centering_worst_px": max(scores), "centering_tolerance_px": tolerance,
        "centering_repeatability": score_summary(scores),
        "ellipticity_error_pct": float(np.median(ellipses)),
        "ellipticity_passed": all(value <= ellipse_tolerance for value in ellipses),
        "ellipticity_tolerance_pct": ellipse_tolerance,
        "measurement_repetitions": len(measurements),
        "score_metric": "centering_error_px",
    }
    delta = median_aperture_delta(measurements)
    if delta is not None:
        result["delta_px"] = delta
    return result
