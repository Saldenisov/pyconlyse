"""Alternating least squares iteration and fit results from SK-Ana."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Sequence, Union

import numpy as np
from .als_solvers import (
    _as_1d_float,
    _as_2d_float,
    _normalize_bool_vector,
    compute_lof,
    optimize_broadening_single,
    solve_C,
    solve_S,
    solve_C_coupled,
    solve_S_coupled,
    _reconstruct_with_broadening,
)


@dataclass
class ALSConfig:
    n_components: int = 2
    n_start: Optional[int] = None
    maxiter: int = 100
    thresh: float = 1e-3
    init_method: str = "svd"
    opt_s_first: bool = True
    nonneg_c: bool = True
    nonneg_s: Union[bool, Sequence[bool]] = True
    uni_s: bool = False
    norm_s: bool = True
    sum_norm: bool = False
    norm_mode: str = "intensity"
    smooth: float = 0.0
    close_c: bool = False
    w_close_c: float = 0.0
    hard_s0: bool = True
    w_hard_s0: float = 1.0
    broadening: Union[bool, Sequence[bool]] = False
    broadening_max_pct: float = 10.0
    correction_spectra: bool = False
    correction_lambda: float = 0.0
    random_state: int = 42
    batch_solver: Optional[Callable] = None


@dataclass
class ALSResult:
    c: np.ndarray
    s: np.ndarray
    model: np.ndarray
    resid: np.ndarray
    rss: float
    iter: int
    lof: float
    converged: bool
    msg: str
    g: Optional[np.ndarray] = None
    broadening_vec: Optional[np.ndarray] = None
    n_fixed: int = 0
    lambda_corr: float = 0.0
    meta: Dict[str, Any] = field(default_factory=dict)


def run_als_iteration(
    c: np.ndarray,
    psi: np.ndarray,
    s: np.ndarray,
    x_c: np.ndarray,
    x_s: np.ndarray,
    config: ALSConfig,
    null_c: Optional[np.ndarray] = None,
    s0: Optional[np.ndarray] = None,
    g: Optional[np.ndarray] = None,
    n_fixed: int = 0,
) -> ALSResult:
    """Main ALS iterative loop (standard, broadening, or coupled mode)."""
    c = _as_2d_float(c, "c")
    psi = _as_2d_float(psi, "psi")
    s = _as_2d_float(s, "s")
    _ = _as_1d_float(x_c, "x_c")
    _ = _as_1d_float(x_s, "x_s")

    n_components = c.shape[1]
    if n_components != s.shape[1]:
        raise ValueError("C and S must have identical component count.")

    broadening_vec = _normalize_bool_vector(config.broadening, n_components)
    broadening_enabled = bool(np.any(broadening_vec))

    if config.correction_spectra and broadening_enabled:
        raise ValueError(
            "Correction-spectra and broadening modes are mutually exclusive in v1."
        )

    if broadening_enabled:
        if g is None:
            sigma_init = 0.001 * s.shape[0]
            g = np.zeros_like(c)
            for k in range(n_components):
                if broadening_vec[k]:
                    g[:, k] = sigma_init
        else:
            g = _as_2d_float(g, "g")
            if g.shape != c.shape:
                raise ValueError("G must have same shape as C when broadening is enabled.")

    model = _reconstruct_with_broadening(c, s, g, broadening_vec)
    resid = psi - model

    denom = max(float(np.sum(psi**2)), 1e-30)
    oldrss = float(np.sum(resid**2) / denom)
    rd = 1e20

    b = 1 if config.opt_s_first else 0
    iter_idx = 0
    min_steps = 3 if broadening_enabled else 2

    while iter_idx < config.maxiter and (iter_idx < min_steps or abs(rd) > config.thresh):
        iter_idx += 1

        if config.correction_spectra and n_fixed > 0:
            if iter_idx % 2 == b:
                s = solve_S_coupled(
                    c=c,
                    data=psi,
                    s=s,
                    x_s=x_s,
                    nonneg_s=config.nonneg_s,
                    uni_s=config.uni_s,
                    s0=s0,
                    norm_s=config.norm_s,
                    smooth=config.smooth,
                    sum_s=config.sum_norm,
                    hard_s0=config.hard_s0,
                    w_hard_s0=config.w_hard_s0,
                    n_fixed=n_fixed,
                    lambda_corr=config.correction_lambda,
                    norm_mode=config.norm_mode,
                )
            else:
                c = solve_C_coupled(
                    s=s,
                    data=psi,
                    c=c,
                    nonneg_c=config.nonneg_c,
                    null_c=null_c,
                    close_c=config.close_c,
                    w_close_c=config.w_close_c,
                    n_fixed=n_fixed,
                )
        elif broadening_enabled:
            step = iter_idx % 3
            if step == (b % 3):
                s = solve_S(
                    c=c,
                    data=psi,
                    s=s,
                    x_s=x_s,
                    nonneg_s=config.nonneg_s,
                    uni_s=config.uni_s,
                    s0=s0,
                    norm_s=config.norm_s,
                    smooth=config.smooth,
                    sum_s=config.sum_norm,
                    hard_s0=config.hard_s0,
                    w_hard_s0=config.w_hard_s0,
                    norm_mode=config.norm_mode,
                    g=g,
                )
            elif step == ((b + 1) % 3):
                c = solve_C(
                    s=s,
                    data=psi,
                    c=c,
                    nonneg_c=config.nonneg_c,
                    null_c=null_c,
                    close_c=config.close_c,
                    w_close_c=config.w_close_c,
                    g=g,
                )
            else:
                sigma_max = (config.broadening_max_pct / 100.0) * s.shape[0]
                for i in range(psi.shape[0]):
                    g_opt = optimize_broadening_single(
                        data_row=psi[i, :],
                        c_row=c[i, :],
                        s=s,
                        g_init=g[i, :],
                        sigma_max=sigma_max,
                        broadening_vec=broadening_vec,
                    )
                    for k in range(n_components):
                        if broadening_vec[k]:
                            g[i, k] = g_opt[k]
        else:
            if iter_idx % 2 == b:
                s = solve_S(
                    c=c,
                    data=psi,
                    s=s,
                    x_s=x_s,
                    nonneg_s=config.nonneg_s,
                    uni_s=config.uni_s,
                    s0=s0,
                    norm_s=config.norm_s,
                    smooth=config.smooth,
                    sum_s=config.sum_norm,
                    hard_s0=config.hard_s0,
                    w_hard_s0=config.w_hard_s0,
                    norm_mode=config.norm_mode,
                    g=None,
                    batch_solver=config.batch_solver,
                )
            else:
                c = solve_C(
                    s=s,
                    data=psi,
                    c=c,
                    nonneg_c=config.nonneg_c,
                    null_c=null_c,
                    close_c=config.close_c,
                    w_close_c=config.w_close_c,
                    g=None,
                    batch_solver=config.batch_solver,
                )

        model = _reconstruct_with_broadening(c, s, g, broadening_vec)
        resid = psi - model

        rss = float(np.sum(resid**2) / denom)
        if oldrss <= 0:
            rd = 0.0
        else:
            rd = (oldrss - rss) / oldrss
        oldrss = rss

        if not np.isfinite(rd):
            raise RuntimeError("ALS diverged: non-finite relative difference.")

    lof = compute_lof(model, psi)
    converged = bool(abs(rd) <= config.thresh)
    msg = (
        f"Dimension: {s.shape[1]}, |RD|={abs(rd):.3g}, "
        f"threshold={config.thresh:g}, LOF={lof:.3g}%"
    )

    return ALSResult(
        c=c,
        s=s,
        model=model,
        resid=resid,
        rss=float(oldrss),
        iter=iter_idx,
        lof=float(lof),
        converged=converged,
        msg=msg,
        g=g,
        broadening_vec=broadening_vec,
        n_fixed=int(n_fixed),
        lambda_corr=float(config.correction_lambda),
    )
