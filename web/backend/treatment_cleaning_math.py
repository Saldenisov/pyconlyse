"""Numerical operations shared by the cleaning preview and SAM analysis."""

import numpy as np


def _exact_integer_sums(data: np.ndarray) -> bool:
    """Bound even the largest partial wavelength sum by float64's exact range."""
    if data.dtype.kind not in "iu":
        return False
    limits = np.iinfo(data.dtype)
    return data.shape[0] * max(abs(limits.min), limits.max) <= 2**53


def kinetics_traces(maps, *, context: str) -> np.ndarray:
    """Average over wavelengths without building a second acquisition in memory."""
    first = maps[0]
    if not (
        isinstance(first, np.ndarray)
        and first.ndim == 2
        and all(isinstance(data, np.ndarray) and data.shape == first.shape for data in maps)
    ):
        # Preserve NumPy's conversion and shape errors for mixed or ragged input.
        stack = np.asarray(maps, dtype=float)
        if stack.ndim != 3:
            raise ValueError(f"{context} requires map-based treatment data")
        return np.mean(stack, axis=1)

    traces = np.empty((len(maps), first.shape[1]), dtype=float)
    buffer = None
    for index, data in enumerate(maps):
        # NumPy averages integer counts in float64 by default. Otherwise
        # match the C-order stack even for transposed and reversed views.
        if (data.dtype != float or not data.flags.c_contiguous) and not _exact_integer_sums(data):
            if buffer is None:
                buffer = np.empty(first.shape, dtype=float)
            buffer[:] = data
            data = buffer
        np.mean(np.asarray(data), axis=0, out=traces[index])
    return traces


def can_use_log_scale(traces: np.ndarray) -> bool:
    """Require at least one finite value and no finite zeros or negatives."""
    minimum = np.min(traces, initial=np.inf)
    if not np.isfinite(minimum):
        # Ignore NaN and both infinities without copying every finite sample.
        # The initial value survives if the mask excludes the entire array.
        minimum = np.min(traces, where=np.isfinite(traces), initial=np.inf)
    return bool(0 < minimum < np.inf)


def map_surface(data, trace: np.ndarray) -> float:
    # The original surface reduction follows the source strides, which can
    # change rounding at the rejection threshold for non-C-contiguous maps.
    if not isinstance(data, np.ndarray) or (
        not data.flags.c_contiguous and not _exact_integer_sums(data)
    ):
        trace = np.mean(np.asarray(data, dtype=float), axis=0)
    return float(np.sum(trace))


def sam_angles_and_surface(traces: np.ndarray) -> tuple[list[float], float]:
    ref_array = np.mean(traces, axis=0)
    reference_norm = np.linalg.norm(ref_array)
    if reference_norm == 0:
        raise ValueError("Cannot compute SAM on zero-intensity reference data")
    ref_vector = ref_array / reference_norm

    spectral_angles = []
    for trace in traces:
        trace_norm = np.linalg.norm(trace)
        if trace_norm == 0:
            spectral_angles.append(float("inf"))
            continue
        dot_product = float(np.dot(trace / trace_norm, ref_vector))
        spectral_angles.append(float(np.degrees(np.arccos(np.clip(dot_product, -1.0, 1.0)))))

    average_surface = float(np.sum(ref_array))
    if average_surface == 0:
        raise ValueError("Cannot apply surface filtering on zero-intensity data")

    return spectral_angles, average_surface
