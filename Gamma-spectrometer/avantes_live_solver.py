"""Shared-design least squares for the one to three components of a live preview."""

from itertools import combinations

import numpy as np


def solve_live_profiles(design, data, nonnegative):
    """Return one row per spectrum, or None to use SK-Ana's scalar solver.

    For NNLS there are at most seven nonempty sets of active components.
    At the minimum, active coefficients are nonnegative and no inactive
    column has a positive projection on the residual. Each face needs one
    small factorization, shared by every wavelength with the same design.
    """
    rows, rank = design.shape
    if not 1 <= rank <= 3 or rows < rank or not np.isfinite(data).all() or not np.isfinite(design).all():
        return None
    try:
        if not nonnegative:
            return np.linalg.lstsq(design, data, rcond=None)[0].T
        active = np.flatnonzero(np.any(design != 0, axis=0))
        result = np.zeros((data.shape[1], rank))
        if not len(active):
            return result
        # Avoid choosing a different decomposition on nearly dependent columns.
        if np.linalg.cond(design[:, active]) > 1e5:
            return None
        gram = design.T @ design
        projected = np.einsum("ij,ik->jk", design, data)
        if not np.isfinite(gram).all() or not np.isfinite(projected).all():
            return None
        tolerance = 10 * max(design.shape) * np.finfo(float).eps
        boundary = projected.max(axis=0)
        if ((boundary > 0) & (boundary <= tolerance)).any():
            # SciPy versions differ in their handling of tiny positive signals.
            return None
        pending = np.flatnonzero(boundary > tolerance)
        for size in range(1, len(active) + 1):
            for subset in combinations(active, size):
                if not pending.size:
                    return result
                indices = list(subset)
                inverse = np.linalg.pinv(design[:, indices])
                # Index the small coefficient matrix, not a copy of the input spectra.
                coefficients = np.einsum("ij,jk->ik", inverse, data)[:, pending]
                feasible = (coefficients >= 0).all(axis=0)
                inactive = [i for i in active if i not in subset]
                if inactive:
                    residual = projected[np.ix_(inactive, pending)] - gram[np.ix_(inactive, indices)] @ coefficients
                    feasible &= (residual <= tolerance).all(axis=0)
                result[np.ix_(pending[feasible], indices)] = coefficients[:, feasible].T
                pending = pending[~feasible]
        if not pending.size:
            return result
    except np.linalg.LinAlgError:
        pass
    return None
