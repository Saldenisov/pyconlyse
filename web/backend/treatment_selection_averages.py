"""Numerical selection windows and the two-column-per-range export layout."""

import numpy as np


class AverageAxis:
    """Search an ascending view but report offsets in detector order."""

    def __init__(self, variables):
        values = np.asarray(variables, dtype=float)
        if values.ndim != 1 or not np.isfinite(values).all():
            raise ValueError("Expected a finite 1D selection axis")
        self.descending = bool(values.size and values[0] > values[-1])
        self.values = values[::-1] if self.descending else values
        if np.any(self.values[1:] < self.values[:-1]):
            raise ValueError("Selection axis must be monotonic")

    def bounds(self, center, width):
        values = self.values
        if not np.isfinite(center) or not np.isfinite(width) or width < 0:
            raise ValueError("Invalid range center or width")
        if not values.size or not values[0] <= center <= values[-1]:
            return None
        start = int(np.searchsorted(values, center - width, side="left"))
        stop = int(np.searchsorted(values, center + width, side="right"))
        if start >= stop:
            return None
        actual = round(float(values[stop - 1] - values[start]) / 2.0, 1)
        if self.descending:
            return values.size - stop, values.size - start, actual
        return start, stop, actual


def average_table(data, variables, x_values, axis, ranges):
    search = AverageAxis(variables)
    if (
        data.ndim != 2
        or data.shape[axis] != search.values.size
        or x_values.shape != (data.shape[1 - axis],)
    ):
        raise ValueError("Selection axes do not match the detector map")
    selected = []
    for center, width in ranges:
        bounds = search.bounds(center, width)
        if bounds is not None:
            start, stop, actual = bounds
            selected.append(
                dict(
                    center=float(center),
                    width=actual,
                    lower_index=start,
                    upper_index=stop,
                )
            )
    if not selected:
        raise ValueError(
            "None of the requested ranges fit inside the selected file axes"
        )

    # Fill the final contiguous columns directly, including the two header values.
    columns = np.empty((2 * len(selected), 1 + x_values.size), dtype=float)
    columns[::2, 1:] = x_values
    for i, window in enumerate(selected):
        part = slice(window["lower_index"], window["upper_index"])
        cut = data[part, :] if axis == 0 else data[:, part]
        columns[2 * i, 0] = window["width"]
        columns[2 * i + 1, 0] = window["center"]
        np.mean(cut, axis=axis, out=columns[2 * i + 1, 1:])
    return columns.T, selected
