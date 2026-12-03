"""Find a visible clipping edge before a bounded mirror search.

The observer owns iris motion and independent camera measurements. This module
never moves a mirror, changes a preset, or treats a dark image as an objective.
"""
from math import hypot

import numpy as np


def clipping_change(reference, sample, loss_fraction=0.15, drift_px=2.0):
    area = float(reference["area"])
    loss = 1.0 - float(sample["area"]) / area if area > 0 else 0.0
    drift = hypot(*(float(b) - float(a) for a, b in
                    zip(reference["centroid"], sample["centroid"])))
    return loss >= loss_fraction or drift >= drift_px


def find_capture_window(nominal, observe, *, scan_positions=10, refinements=4,
                        loss_fraction=0.15, drift_px=2.0):
    """Open to 100%, then find repeatable clipping without losing the beam.

    ``observe(opening)`` returns visible/area/centroid/error. Every observation
    is retained; a failed closed sample is bracketed using iris motion only.
    The returned lower endpoint is confirmed visible and remains selected.
    """
    nominal = float(nominal)
    if not 0 < nominal < 100:
        raise ValueError("capture target must be between 0 and 100, excluding endpoints")
    trace = []

    def sample(value):
        result = {**observe(float(value)), "position": float(value)}
        trace.append(result)
        return result

    reference = sample(100.0)
    if not reference.get("visible"):
        raise ValueError("beam is unavailable with the diagnostic iris fully open")
    previous = reference
    for value in np.geomspace(100.0, nominal, scan_positions)[1:]:
        current = sample(value)
        if not current.get("visible"):
            dark = float(value)
            visible = float(previous["position"])
            selected = previous
            for _ in range(refinements):
                mid = (dark + visible) / 2.0
                candidate = sample(mid)
                if candidate.get("visible"):
                    visible, selected = mid, candidate
                else:
                    dark = mid
            selected = sample(visible)
            if not selected.get("visible"):
                raise ValueError("beam visibility is not repeatable at the capture boundary")
            return {"closed": visible, "open": 100.0, "nominal": nominal,
                    "target_reached": False, "clipping_detected": True,
                    "trace": trace}
        if clipping_change(reference, current, loss_fraction, drift_px):
            # Confirm against a freshly reopened image; a single dim pulse
            # must not establish the clipping edge.
            check_open = sample(100.0)
            check_closed = sample(value)
            if not check_open.get("visible") or not check_closed.get("visible"):
                raise ValueError("beam visibility changed while confirming aperture clipping")
            if clipping_change(check_open, check_closed, loss_fraction, drift_px):
                return {"closed": float(value), "open": 100.0, "nominal": nominal,
                        "target_reached": float(value) <= nominal + 1.e-6,
                        "clipping_detected": True, "trace": trace}
        previous = current
    return {"closed": nominal, "open": 100.0, "nominal": nominal,
            "target_reached": True, "clipping_detected": False, "trace": trace}
