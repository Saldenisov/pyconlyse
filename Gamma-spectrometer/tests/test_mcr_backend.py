from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import h5py
import numpy as np

from avantes_analysis import fit_mcr, read_mcr
from avantes_h5 import axes, field, nx, process_revision
from avantes_mcr_backend import fit_matrix
from avantes_run import AvantesRun
from skana_core import COMMIT


class MCRBackendTests(unittest.TestCase):
    def test_invalid_matrix_inputs_rejected_before_fit(self):
        matrix = np.ones((4, 5))
        for values, components, options, error in (
            ([1, 2], 1, {}, "finite two-dimensional"),
            (matrix, 6, {}, "Component count"),
            (matrix, 1, {"times": [0, 1]}, "axes must match"),
            (matrix, 1, {"times": [0, 1, 2, float("nan")]}, "axes must be finite"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                fit_matrix(values, components, **options)
        with patch.dict("sys.modules", {"pandas": None}):
            with self.assertRaisesRegex(ValueError, "requires pandas"):
                fit_matrix(matrix, 1)

    def test_rank_one_and_signed_spectra_preserve_reconstruction(self):
        time = np.linspace(0, 1, 12)
        spectrum = np.exp(-np.linspace(0, 2, 16))
        matrix = np.outer(time, spectrum)
        for sign in (1, -1):
            fit = fit_matrix(sign * matrix, 1, max_iter=200, signed_spectra=sign < 0)
            np.testing.assert_allclose(fit["fitted"], sign * matrix, atol=1e-10)
            self.assertTrue(np.all(fit["amplitudes"] >= 0))
            self.assertEqual(fit["commit"], COMMIT)

    def test_zero_components_are_valid_for_a_zero_change_matrix(self):
        fit = fit_matrix(np.zeros((8, 12)), 2, max_iter=30)
        np.testing.assert_array_equal(fit["fitted"], np.zeros((8, 12)))
        np.testing.assert_array_equal(fit["contribution_norms"], np.zeros(2))

    def test_hdf5_entry_point_baseline_provenance_and_legacy_reader(self):
        with TemporaryDirectory() as directory:
            wavelengths = np.linspace(280, 500, 16)
            run = AvantesRun.create(
                Path(directory) / "test.h5", (wavelengths, wavelengths),
                ["sample", "monitor"], 100, {}, {},
            )
            baseline = np.linspace(0.1, 0.2, 16)
            growth = np.outer(np.linspace(0, 1, 12), np.exp(-np.linspace(0, 2, 16)))
            measured = baseline + growth
            with h5py.File(run.path, "r+") as file:
                entry = file["entry"]
                with process_revision(entry, "blank_correction", "test correction", "1", "test",
                                      {"source": entry["od_live/od"].name}) as (correction, _):
                    field(correction, "anchor_time", [0, 11])
                    field(correction, "anchor_od", np.zeros((2, 16)))
                    data = nx(correction, "data", "NXdata")
                    field(data, "time", np.arange(12))
                    field(data, "wavelength", wavelengths)
                    field(data, "od", measured)
                    axes(data, "od", ("time", "wavelength"))
            path = fit_mcr(run, 1, max_iter=200, subtract_first=True)
            result = read_mcr(run, path)
            self.assertEqual(result["backend"], "SK-Ana Python")
            self.assertTrue(result["subtract_first"])
            np.testing.assert_allclose(result["amplitudes"] @ result["spectra"], growth, atol=1e-10)
            np.testing.assert_allclose(result["residual"], growth - (result["amplitudes"] @ result["spectra"]),
                                       atol=1e-14)
            with h5py.File(run.path, "r+") as file:
                saved = file[path]
                self.assertEqual(saved["parameters/backend_commit"].asstr()[()], COMMIT)
                np.testing.assert_array_equal(saved["baseline_od"][:], baseline)
                np.testing.assert_array_equal(file[result["source"]][:], measured)
                del saved["parameters/subtract_first"]
                del saved["contribution_norms"]
                del saved["data/residual_od"]
            legacy = read_mcr(run, path)
            self.assertFalse(legacy["subtract_first"])
            self.assertIsNone(legacy["residual"])
            np.testing.assert_allclose(legacy["contribution_norms"], result["contribution_norms"])


if __name__ == "__main__":
    unittest.main()
