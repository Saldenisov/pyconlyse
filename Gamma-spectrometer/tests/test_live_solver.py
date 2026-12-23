"""Compare provisional Gamma fits with SK-Ana's individual profile solves."""

import unittest
from unittest.mock import patch

import numpy as np
from scipy.optimize import nnls

from avantes_live_mcr import fit_live_snapshot, LiveSnapshot
from avantes_live_solver import solve_live_profiles
from avantes_mcr_backend import fit_matrix
from skana_core.als_solvers import solve_S


class LiveSolverTests(unittest.TestCase):
    def test_batch_matches_constrained_and_signed_reference_solves(self):
        rng = np.random.default_rng(128)
        for components in (1, 2, 3):
            for positive in (True, False):
                with self.subTest(components=components, nonnegative=positive):
                    design = rng.normal(size=(27, components))
                    values = rng.normal(size=(27, 128))[:, ::2]
                    values[:, 0] = 0
                    if positive:
                        expected = np.array([nnls(design, row)[0] for row in values.T])
                    else:
                        expected = np.linalg.lstsq(design, values, rcond=None)[0].T
                    design.setflags(write=False)
                    values.setflags(write=False)
                    result = solve_live_profiles(design, values, positive)
                    np.testing.assert_allclose(result, expected, rtol=1e-10, atol=1e-12)

    def test_zero_and_dependent_components(self):
        values = np.arange(60.).reshape(10, 6)
        design = np.zeros((10, 2))
        np.testing.assert_array_equal(solve_live_profiles(design, values, True), np.zeros((6, 2)))
        design[:, 1] = 1
        result = solve_live_profiles(design, values, True)
        np.testing.assert_array_equal(result[:, 0], np.zeros(6))
        np.testing.assert_allclose(result[:, 1], values.mean(axis=0))
        design[:, 0] = 1 + np.arange(10.) * 1e-10
        self.assertIsNone(solve_live_profiles(design, values, True))
        args = (design, values, np.zeros((6, 2)), np.arange(6.))
        np.testing.assert_array_equal(solve_S(*args, batch_solver=solve_live_profiles), solve_S(*args))
        self.assertIsNone(solve_live_profiles(np.ones((10, 1)), values * 1e-20, True))
        self.assertIsNone(solve_live_profiles(np.ones((10, 4)), values, True))

    def test_live_and_archive_share_normalization_but_only_live_batches(self):
        rng = np.random.default_rng(47)
        times = np.arange(12.)
        waves = np.linspace(300., 610., 39)
        od = rng.uniform(.001, .01, (12, 39))
        snap = LiveSnapshot(waves, times, od, 1, 0.)
        with patch("skana_core.als_solvers._safe_solve", side_effect=AssertionError("per-channel solve")):
            live = fit_live_snapshot(snap, 2)
        with patch("avantes_live_mcr.solve_live_profiles", side_effect=AssertionError("archive batch")):
            archived = fit_matrix(od - od[0], 2, max_iter=80, times=times, wavelengths=waves)
        for key in ("spectra", "amplitudes", "fitted", "residual", "rmse"):
            np.testing.assert_allclose(live[key], archived[key], rtol=1e-8, atol=1e-11)
        for key in ("iterations", "converged"):
            self.assertEqual(live[key], archived[key])
