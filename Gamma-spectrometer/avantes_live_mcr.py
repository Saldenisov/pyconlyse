"""Bounded, read-only MCR-ALS snapshots for an acquisition in progress."""

from dataclasses import dataclass
from itertools import permutations

import h5py
import numpy as np

from avantes_live_solver import solve_live_profiles
from avantes_mcr_backend import fit_matrix
from avantes_run_view import read_od_view


LIVE_ROWS = 240
LIVE_ITERATIONS = 80


@dataclass(frozen=True)
class LiveSnapshot:
    wavelength: np.ndarray
    time: np.ndarray
    od: np.ndarray
    reference_count: int
    latest_reference: float


def read_live_snapshot(run):
    """Copy committed rows on the acquisition thread, then release the HDF5 handle."""
    with h5py.File(run.path, "r") as file:
        entry = run._writable_entry(file)
        wavelength, od, elapsed = read_od_view(file, 2, "od_raw", None, LIVE_ROWS)
        blanks = entry["blanks"]
        anchors = [blanks[key] for key in sorted(blanks)]
        anchor_time = np.array([anchor["anchor_time"][()] for anchor in anchors])
        anchor_od = np.array([anchor["od"][:] for anchor in anchors])
    if len(anchors) > 1:
        left = np.clip(np.searchsorted(anchor_time, elapsed, side="right") - 1, 0, len(anchors) - 2)
        right = left + 1
        fraction = np.clip((elapsed - anchor_time[left]) / (anchor_time[right] - anchor_time[left]), 0, 1)[:, None]
        drift = anchor_od - anchor_od[0]
        interpolated = (1 - fraction) * drift[left] + fraction * drift[right]
        interpolated = np.where(fraction == 0, drift[left], interpolated)
        od = od - np.where(fraction == 1, drift[right], interpolated)
    return LiveSnapshot(wavelength, elapsed, od, len(anchors), float(anchor_time[-1]) if anchors else -np.inf)


def fit_live_snapshot(snapshot, components, *, subtract_first=True, **options):
    """Fit only finite spectra, retaining the sample time and detector wavelength axes."""
    rows = np.isfinite(snapshot.od).any(axis=1)
    od = snapshot.od[rows]
    columns = np.isfinite(od).all(axis=0)
    if min(rows.sum(), columns.sum()) <= components:
        raise ValueError(f"Waiting for at least {components + 1} valid spectra and wavelengths.")
    od = od[:, columns]
    if subtract_first:
        od = od - od[0]
    wavelength, elapsed = snapshot.wavelength[columns], snapshot.time[rows]
    fit = fit_matrix(od, components, LIVE_ITERATIONS, times=elapsed, wavelengths=wavelength,
                     batch_solver=solve_live_profiles, **options)
    fit.update(time=elapsed, wavelength=wavelength)
    return fit


def align_components(previous, current, *, signed=False):
    """Use spectral similarity to keep component colors stable across fits."""
    spectra = current["spectra"]
    if previous is None or len(previous["spectra"]) != len(spectra):
        return current
    _, old_indices, new_indices = np.intersect1d(
        previous["wavelength"], current["wavelength"], return_indices=True,
    )
    if len(old_indices) < 2:
        return current
    old = previous["spectra"][:, old_indices]
    new = spectra[:, new_indices]
    norms = np.outer(np.linalg.norm(old, axis=1), np.linalg.norm(new, axis=1))
    similarity = np.divide(old @ new.T, norms, out=np.zeros_like(norms), where=norms > 0)
    scores = np.abs(similarity) if signed else similarity
    indices = np.arange(len(spectra))
    order = list(max(permutations(indices), key=lambda candidate: scores[indices, candidate].sum()))
    signs = np.where(similarity[indices, order] < 0, -1, 1) if signed else np.ones(len(spectra))
    return dict(current, spectra=spectra[order] * signs[:, None],
                amplitudes=current["amplitudes"][:, order] * signs)
