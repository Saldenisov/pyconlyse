"""Map saved physical preview bounds to the full axes of another file."""

import json
import math

import numpy as np


_TIME_SECONDS = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}


def parse_locked_ranges(raw):
    try:
        if len(raw) > 1024:
            raise ValueError()
        payload = json.loads(raw)
        if not isinstance(payload, dict) or set(payload) != {"wavelength_nm", "delay", "time_unit"}:
            raise ValueError()
        for key in ("wavelength_nm", "delay"):
            bounds = payload[key]
            if not isinstance(bounds, list) or len(bounds) != 2 or not all(
                type(value) in (float, int) and abs(value) <= 1e100 for value in bounds
            ):
                raise ValueError()
        if not isinstance(payload["time_unit"], str) or len(payload["time_unit"]) > 32:
            raise ValueError()
        return payload
    except (ValueError, RecursionError):
        raise ValueError("Invalid locked preview ranges") from None


def _time_unit(value):
    unit = str(value or "").strip().lower().replace("µ", "u").replace("μ", "u")
    return "" if unit and set(unit) == {"?"} else unit


def _nearest_bounds(axis, bounds):
    if not axis.size or not np.isfinite(axis).all():
        return None, False
    differences = np.diff(axis)
    if not (np.all(differences >= 0) or np.all(differences <= 0)):
        return None, False
    available_min, available_max = float(np.min(axis)), float(np.max(axis))
    start, stop = sorted(bounds)
    if (stop < available_min and not math.isclose(stop, available_min)) or (
        start > available_max and not math.isclose(start, available_max)
    ):
        return None, False
    clipped = (start < available_min and not math.isclose(start, available_min)) or (
        stop > available_max and not math.isclose(stop, available_max)
    )
    indexes = sorted(int(np.argmin(np.abs(axis - bound))) for bound in (start, stop))
    return indexes, clipped


def resolve_locked_ranges(ranges, wavelengths, timedelays, time_scale):
    source_unit, target_unit = _time_unit(ranges["time_unit"]), _time_unit(time_scale)
    delay = ranges["delay"]
    if source_unit != target_unit:
        if source_unit not in _TIME_SECONDS or target_unit not in _TIME_SECONDS:
            return None, "incompatible_time_unit"
        factor = _TIME_SECONDS[source_unit] / _TIME_SECONDS[target_unit]
        delay = [value * factor for value in delay]

    x, wavelength_clipped = _nearest_bounds(wavelengths, ranges["wavelength_nm"])
    y, delay_clipped = _nearest_bounds(timedelays, delay)
    if x is None or y is None:
        return None, "outside_axes"
    return dict(zip(("x1", "x2", "y1", "y2"), (*x, *y))), (
        "clipped" if wavelength_clipped or delay_clipped else "applied"
    )
