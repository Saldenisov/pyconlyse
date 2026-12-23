"""Bounded views of committed OD rows in both Gamma HDF5 schemas."""

import numpy as np

from avantes_h5 import published_processes


OD_DATASETS = ("od_raw", "od_delta", "od_corrected", "od_reprocessed")


def _time_bound(times, count, value, side):
    """Locate a boundary in a sorted committed prefix without reading the whole axis."""
    start, stop = 0, count
    while stop - start > 4096:
        mid = (start + stop) // 2
        if np.searchsorted(times[mid:mid + 1], value, side=side):
            start = mid + 1
        else:
            stop = mid
    return start + int(np.searchsorted(times[start:stop], value, side=side))


def _time_selection(times, committed, time_range, limit):
    # A sliced NumPy view would retain the complete timestamp array until
    # every plot and in-flight analysis releases its snapshot.
    count = slice(None, committed).indices(len(times))[1]
    first, last = 0, count
    if time_range is not None:
        first = _time_bound(times, count, time_range[0], "left")
        last = _time_bound(times, count, time_range[1], "right")
    stride = max(1, (last - first + limit - 1) // limit)
    if last > first:
        first += (last - first - 1) % stride
    return slice(first, last, stride)


def read_od_view(file, version, dataset, time_range, limit):
    """Read at most limit rows, keeping the last recorded point in the range."""
    if dataset not in (*OD_DATASETS, "od_vs_blank", "blank_drift"):
        raise ValueError(f"Unknown OD dataset: {dataset}")
    if version == 1:
        rows = file["measurements"]
        times = rows["time_s"]
        wavelengths = file["wavelength_nm/ch1"][:]
        initial = file["blanks"].get("00000000")
        basis = initial["od_raw"][:] if initial is not None and initial.attrs["initial"] else None
        signal = rows.get("od_raw" if dataset == "od_vs_blank" else dataset)
    else:
        entry = file["entry"]
        rows = entry["acquisition"]
        times = rows["time"]
        wavelengths = entry["od_live/wavelength"][:]
        initial = entry["blanks"].get("00000000")
        basis = initial["od"][:] if initial is not None and initial["initial"][()] else None
        if dataset in {"od_corrected", "blank_drift"}:
            latest = next(reversed(list(published_processes(entry, "blank_correction"))), None)
            name = "od" if dataset == "od_corrected" else "blank_drift"
            signal = latest[f"data/{name}"] if latest is not None else None
        elif dataset == "od_reprocessed":
            latest = next(reversed(list(published_processes(entry, "raw_recalculation"))), None)
            signal = latest["data/od"] if latest is not None else None
        else:
            signal = entry["od_live/delta_od" if dataset == "od_delta" else "od_live/od"]
    selection = _time_selection(times, int(rows.attrs["committed_rows"]), time_range, limit)
    selected_times = times[selection]
    shape = (len(selected_times), len(wavelengths))
    # The HDF5 slice is already a private array. Reuse complete float64
    # selections and pad only when a processed dataset lags acquisition.
    available = signal[selection] if signal is not None and selection.start < len(signal) else None
    if available is not None and available.shape == shape:
        values = np.asarray(available, dtype=float)
    else:
        values = np.full(shape, np.nan)
        if available is not None:
            values[:len(available)] = available
    if dataset == "od_vs_blank":
        if basis is None:
            values.fill(np.nan)
        else:
            values -= basis
    return wavelengths, values, selected_times
