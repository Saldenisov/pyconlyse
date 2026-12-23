"""Bounded views of committed OD rows in both Gamma HDF5 schemas."""

import numpy as np

from avantes_h5 import published_processes


OD_DATASETS = ("od_raw", "od_delta", "od_corrected", "od_reprocessed")


def read_od_view(file, version, dataset, time_range, limit):
    """Read at most limit rows, keeping the last recorded point in the range."""
    if dataset not in (*OD_DATASETS, "od_vs_blank", "blank_drift"):
        raise ValueError(f"Unknown OD dataset: {dataset}")
    if version == 1:
        rows = file["measurements"]
        times = rows["time_s"][:int(rows.attrs["committed_rows"])]
        wavelengths = file["wavelength_nm/ch1"][:]
        initial = file["blanks"].get("00000000")
        basis = initial["od_raw"][:] if initial is not None and initial.attrs["initial"] else None
        signal = rows.get("od_raw" if dataset == "od_vs_blank" else dataset)
    else:
        entry = file["entry"]
        rows = entry["acquisition"]
        times = rows["time"][:int(rows.attrs["committed_rows"])]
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
    first, last = 0, len(times)
    if time_range is not None:
        first = int(np.searchsorted(times, time_range[0], side="left"))
        last = int(np.searchsorted(times, time_range[1], side="right"))
    stride = max(1, (last - first + limit - 1) // limit)
    first += (last - first - 1) % stride if last > first else 0
    selection = slice(first, last, stride)
    selected_times = times[selection]
    values = np.full((len(selected_times), len(wavelengths)), np.nan)
    if signal is not None and first < len(signal):
        available = signal[selection]
        values[:len(available)] = available
    if dataset == "od_vs_blank":
        values[:] = values - basis if basis is not None else np.nan
    return wavelengths, values, selected_times
