"""Matrix interface to the user's SK-Ana Python MCR-ALS implementation."""

import numpy as np

from skana_core import BRANCH, COMMIT, REPOSITORY


def fit_matrix(matrix, components, max_iter=1000, *, times=None, wavelengths=None,
               signed_spectra=False, signed_amplitudes=False, init_method="svd",
               random_state=42, batch_solver=None):
    """Fit already-corrected spectra without adding an optical-drift component."""
    try:
        import pandas as pd
        from skana_core.spectrokinetic_transformers import MCRALSTransformer
    except ImportError as exc:
        raise ValueError(
            "SK-Ana requires pandas and scikit-learn. Run install_gamma_packages.ps1."
        ) from exc

    values = np.asarray(matrix, dtype=float)
    if values.ndim != 2 or not np.isfinite(values).all():
        raise ValueError("MCR input must be a finite two-dimensional matrix")
    if not 1 <= components <= min(values.shape) or max_iter < 1:
        raise ValueError("Component count and iteration limit must fit the input")
    times = np.arange(len(values), dtype=float) if times is None else np.asarray(times, dtype=float)
    wavelengths = (np.arange(values.shape[1], dtype=float) if wavelengths is None
                   else np.asarray(wavelengths, dtype=float))
    if times.shape != (len(values),) or wavelengths.shape != (values.shape[1],):
        raise ValueError("Time and wavelength axes must match the input matrix")
    if not np.isfinite(times).all() or not np.isfinite(wavelengths).all():
        raise ValueError("MCR axes must be finite")

    transformer = MCRALSTransformer(
        n_components=components, init_method=init_method, maxiter=max_iter,
        thresh=1e-8, opt_s_first=signed_spectra,
        nonneg_c=not signed_amplitudes, nonneg_s=not signed_spectra,
        norm_s=True, norm_mode="intensity", random_state=random_state, batch_solver=batch_solver,
    )
    payload = pd.DataFrame([{
        "spectro_matrix": values, "delay_axis": times, "wavelength_axis": wavelengths,
    }])
    output = transformer.transform(payload).iloc[0]
    amplitudes = np.asarray(output["als_C"], dtype=float)
    spectra = np.asarray(output["als_S"], dtype=float).T
    if not np.isfinite(amplitudes).all() or not np.isfinite(spectra).all():
        raise ValueError("SK-Ana returned non-finite component profiles")

    # Preserve the common L2 amplitude scale used by existing Gamma files.
    # A zero component is valid when the requested rank is redundant.
    norms = np.linalg.norm(spectra, axis=1)
    amplitudes = amplitudes * norms
    spectra = spectra / np.where(norms > 0, norms, 1)[:, None]
    fitted = amplitudes @ spectra
    residual = values - fitted
    denominator = np.linalg.norm(values)
    contribution_norms = np.linalg.norm(amplitudes, axis=0) * np.linalg.norm(spectra, axis=1)
    return dict(
        amplitudes=amplitudes, spectra=spectra, fitted=fitted, residual=residual,
        rmse=float(np.sqrt(np.mean(residual ** 2))),
        relative_residual=float(np.linalg.norm(residual) / denominator) if denominator else 0.0,
        contribution_norms=contribution_norms,
        iterations=int(output["als_iter"]), converged=bool(output["als_converged"]),
        repository=REPOSITORY, branch=BRANCH, commit=COMMIT,
        initialization=init_method,
    )
