"""Check the bundled SK-Ana solvers on known spectral and kinetic profiles."""

import unittest

import numpy as np
import pandas as pd

from skana_core.spectrokinetic_transformers import (
    ALSConfig, MCRALSTransformer, SpectroSVDTransformer, convolve_spectrum,
    enforce_unimodal, optimize_broadening_single, run_als_iteration,
    solve_C, solve_C_coupled, solve_S, solve_S_coupled,
)


class SolverTests(unittest.TestCase):
    def setUp(self):
        self.delay = np.arange(8.)
        self.grid = np.arange(21.)
        self.spectra = np.column_stack((np.exp(-((self.grid - 6) / 2) ** 2),
                                        np.exp(-((self.grid - 14) / 2) ** 2)))
        self.kinetics = np.column_stack((self.delay / self.delay[-1], 1 - self.delay / self.delay[-1]))
        self.data = self.kinetics @ self.spectra.T

    def frame(self, samples=1):
        return pd.DataFrame([dict(spectro_matrix=self.data.copy(), delay_axis=self.delay.copy(),
                                  wavelength_axis=self.grid.copy(), group="test")
                             for _ in range(samples)])

    def test_svd_residual_and_masks(self):
        frame = self.frame()
        frame["include_delay"] = [np.arange(8) > 0]
        frame["include_wavelength"] = [np.arange(21) < 20]
        result = SpectroSVDTransformer(model_rank=2, delay_mask_col="include_delay",
                                       wavelength_mask_col="include_wavelength").fit_transform(frame).iloc[0]
        np.testing.assert_allclose(result.svd_model_rank_matrix, self.data[1:, :-1], atol=1e-12)
        self.assertLess(float(np.linalg.norm(result.svd_residual_rank_matrix)), 1e-12)
        with self.assertRaises(KeyError):
            SpectroSVDTransformer().transform(frame.drop(columns="spectro_matrix"))

    def test_group_strategies_reconstruct_each_run(self):
        frame = self.frame(2)
        for strategy in ("mean", "tile_delay"):
            transformer = MCRALSTransformer(decomposition_mode="group", group_col="group",
                                            group_strategy=strategy, n_components=2, maxiter=200,
                                            init_method="nmf", thresh=1e-9)
            output = transformer.fit_transform(frame)
            for _, row in output.iterrows():
                self.assertEqual(row.als_C.shape, self.kinetics.shape)
                self.assertEqual(row.als_meta["group_size"], 2)
                np.testing.assert_allclose(row.als_model, self.data, atol=2e-3)
        frame.at[1, "delay_axis"] = self.delay + 1
        with self.assertRaisesRegex(ValueError, "identical delay axes"):
            MCRALSTransformer(decomposition_mode="group", group_col="group",
                              group_strategy="mean").transform(frame)

    def test_alignment_and_restart(self):
        frame = self.frame(2)
        frame.at[1, "wavelength_axis"] = self.grid + 0.01
        transformer = MCRALSTransformer(decomposition_mode="group", group_col="group")
        with self.assertRaisesRegex(ValueError, "wavelength"):
            transformer.transform(frame)
        transformer.set_params(allow_group_wavelength_interpolation=True, init_method="pca")
        self.assertEqual(transformer.transform(frame).iloc[1].als_model.shape, self.data.shape)
        row = MCRALSTransformer(n_components=2)
        row.transform(self.frame())
        row.set_params(init_method="restart")
        self.assertEqual(row.transform(self.frame()).iloc[0].als_model.shape, self.data.shape)
        with self.assertRaisesRegex(ValueError, "requires restart"):
            MCRALSTransformer(init_method="restart").transform(self.frame())

    def test_presence_and_fixed_spectrum(self):
        frame = self.frame()
        frame["mask"] = [np.array([0., 1.])]
        frame["known"] = [dict(spectra=self.spectra[::2, 0], wavelength=self.grid[::2])]
        model = MCRALSTransformer(n_components=2, presence_mask_col="mask",
                                  fixed_spectra_col="known", interpolate_fixed=True, maxiter=12)
        result = model.transform(frame).iloc[0]
        np.testing.assert_allclose(result.als_C[:, 0], 0)
        np.testing.assert_allclose(result.als_S[:, 0], np.interp(self.grid, self.grid[::2], self.spectra[::2, 0]))
        frame.at[0, "mask"] = np.ones(3)
        with self.assertRaisesRegex(ValueError, "Presence mask"):
            model.transform(frame)

    def test_parameters_reject_inconsistent_calibrations(self):
        frame = self.frame()
        settings_and_errors = (
            ({"n_components": 0}, "must be >= 1"),
            ({"n_components": 1, "fixed_spectra": self.spectra, "correction_spectra": True}, "2\*n_fixed"),
            ({"fixed_spectra": self.spectra[0:2]}, "wavelength length mismatch"),
            ({"fixed_spectra": self.spectra[0:2], "interpolate_fixed": True}, "required for interpolation"),
            ({"fixed_spectra": self.spectra[0:2], "interpolate_fixed": True,
              "fixed_wavelength_axis": self.grid}, "must match fixed spectra rows"),
            ({"fixed_spectra": self.spectra[None]}, "must be 1D or 2D"),
            ({"nonneg_s": [True]}, "vector length"),
            ({"broadening": [True]}, "vector length"),
            ({"init_method": "unknown"}, "Unsupported init_method"),
            ({"decomposition_mode": "group"}, "group_col"),
            ({"decomposition_mode": "group", "group_col": "group", "group_strategy": "other"}, "group_strategy"),
        )
        for options, error in settings_and_errors:
            with self.subTest(options=list(options)), self.assertRaisesRegex(ValueError, error):
                MCRALSTransformer(**options).transform(frame)
        invalid = frame.copy()
        invalid.at[0, "delay_axis"] = self.delay[:-1]
        for transformer in (MCRALSTransformer(), SpectroSVDTransformer()):
            with self.assertRaisesRegex(ValueError, "Matrix shape"):
                transformer.transform(invalid)
        output = MCRALSTransformer(init_method="seq", n_components=3, nonneg_s=[True] * 3,
                                   broadening=[False] * 3).transform(frame).iloc[0]
        self.assertEqual(output.als_C.shape[1], 3)

    def test_broadening_search_and_constraints(self):
        profile = self.spectra[:, 0]
        observed = convolve_spectrum(profile, 1.1)
        best = optimize_broadening_single(observed, np.array([1.]), profile[:, None], np.array([0.]))
        self.assertAlmostEqual(best[0], 1.1, delta=0.03)
        out = run_als_iteration(self.kinetics, self.data, self.spectra, self.delay, self.grid,
                                ALSConfig(n_components=2, broadening=[True, False], maxiter=4))
        self.assertIsNotNone(out.g)
        np.testing.assert_allclose(out.g[:, 1], 0)
        self.assertTrue(np.isfinite(out.model).all())
        with self.assertRaisesRegex(ValueError, "mutually exclusive"):
            run_als_iteration(self.kinetics, self.data, self.spectra, self.delay, self.grid,
                              ALSConfig(broadening=True, correction_spectra=True))
        with self.assertRaisesRegex(ValueError, "same shape"):
            run_als_iteration(self.kinetics, self.data, self.spectra, self.delay, self.grid,
                              ALSConfig(broadening=True), g=np.zeros((2, 1)))

    def test_fixed_and_coupled_least_squares(self):
        slopes = solve_C(self.spectra, self.data, np.zeros_like(self.kinetics), close_c=True, w_close_c=1,
                         null_c=np.ones_like(self.kinetics), g=np.zeros_like(self.kinetics))
        np.testing.assert_allclose(slopes, self.kinetics, atol=1e-12)
        fixed = solve_S(self.kinetics, self.data, self.spectra, self.grid, s0=self.spectra[:, :1],
                        norm_s=False)
        np.testing.assert_allclose(fixed, self.spectra, atol=1e-12)
        soft = solve_S(self.kinetics, self.data, self.spectra, self.grid, s0=self.spectra[:, :1],
                       hard_s0=False, nonneg_s=[False, True], smooth=0.2, uni_s=True)
        self.assertTrue(np.isfinite(soft).all())
        self.assertTrue((soft[:, 1] >= 0).all())
        coupled = solve_C_coupled(self.spectra, self.data, self.kinetics, n_fixed=1)
        self.assertLess(np.linalg.matrix_rank(coupled), 2)
        adjusted = solve_S_coupled(self.kinetics, self.data, self.spectra, self.grid, n_fixed=1,
                                   lambda_corr=0.5, smooth=0.3)
        self.assertAlmostEqual(float(adjusted[:, 1].mean()), 0)
        result = run_als_iteration(self.kinetics, self.data, self.spectra, self.delay, self.grid,
                                   ALSConfig(correction_spectra=True, maxiter=5), n_fixed=1)
        self.assertTrue(np.isfinite(result.model).all())
        profile = enforce_unimodal(np.array([0., 2., 1., 3., 0.]))
        peak = np.argmax(profile)
        self.assertTrue(np.all(np.diff(profile[:peak+1]) >= 0))
        self.assertTrue(np.all(np.diff(profile[peak:]) <= 0))

    def test_solver_dimension_checks_and_degenerate_profiles(self):
        for data, error in ((self.data[:-1], "row count"), (self.data[:, :-1], "wavelength dimension"),
                            (self.data.ravel(), "2D array")):
            with self.assertRaisesRegex(ValueError, error):
                solve_C(self.spectra, data, self.kinetics)
            with self.assertRaisesRegex(ValueError, error):
                solve_S(self.kinetics, data, self.spectra, self.grid)
        with self.assertRaisesRegex(ValueError, "component"):
            solve_C(self.spectra[:, :1], self.data, self.kinetics)
        with self.assertRaisesRegex(ValueError, "components"):
            solve_S(self.kinetics, self.data, self.spectra[:, :1], self.grid)
        with self.assertRaisesRegex(ValueError, "1D array"):
            enforce_unimodal(self.data)
        with self.assertRaisesRegex(ValueError, "number of components"):
            optimize_broadening_single(self.data[0], np.ones(1), self.spectra, np.zeros(2))
        with self.assertRaisesRegex(ValueError, "number of components"):
            optimize_broadening_single(self.data[0], np.ones(2), self.spectra, np.zeros(1))
        np.testing.assert_equal(enforce_unimodal(np.array([2.])), [2.])
        np.testing.assert_allclose(solve_S(self.kinetics, self.data, self.spectra, self.grid, s0=self.spectra),
                                   self.spectra)
        with self.assertRaisesRegex(ValueError, "same wavelength length"):
            solve_S(self.kinetics, self.data, self.spectra, self.grid, s0=self.spectra[1:])
        with self.assertRaisesRegex(ValueError, "identical component"):
            run_als_iteration(self.kinetics, self.data, self.spectra[:, :1], self.delay, self.grid, ALSConfig())
        zero = np.zeros_like(self.kinetics)
        np.testing.assert_allclose(solve_C_coupled(self.spectra, self.data * 0, zero, n_fixed=1), zero)
        self.assertTrue(np.isfinite(solve_S_coupled(self.kinetics, self.data, self.spectra, self.grid)).all())
