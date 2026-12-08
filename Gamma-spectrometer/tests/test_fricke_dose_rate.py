from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from dataclasses import replace

import h5py
import numpy as np

from avantes_fricke import calculate_dose_rate, read_fricke_run
from avantes_run import AvantesRun


class FrickeDoseRateTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        grid = np.array([285, 300, 308, 325, 355, 790, 800, 810], dtype=float)
        self.ferric = np.array([0.65, 1.1, 0.9, 0.4, 0.1, 0, 0, 0])
        fiber = np.array([0.6, 0.5, 0.4, 0.3, 0.2, 0, 0, 0])
        counts = np.full(len(grid), 1000)
        settings = dict(sample_name="Synthetic Fricke", exposure=dict(
            sample_volume_ml=2.0, window_diameter_mm=8.0, path_length_mm=10.0, cell_type="QZ",
        ))
        epoch = 1000
        run = AvantesRun.create(Path(directory.name) / "fricke.h5", (grid, grid), ["ch1", "ch2"], epoch, settings, {})
        run.add_blank(0, [dict(ch1=counts, ch2=counts, metadata={"utc_s": epoch})], np.zeros_like(grid), initial=True)
        for elapsed, source_on in ((10, True), (70, False), (110, True), (170, False)):
            run.mark_irradiation(source_on, epoch + elapsed)
        for elapsed in (0, 20, 30, 40, 50, 60, 85, 120, 130, 140, 150, 160, 190):
            active = np.clip(elapsed - 10, 0, 60) + np.clip(elapsed - 110, 0, 60)
            signal = (0.09 + 0.04 * active / 60) * self.ferric
            if elapsed >= 110:
                signal += 0.015 * self.ferric
            if elapsed in (0, 85, 190):
                signal += 0.20 * self.ferric
            od = signal + 0.001 * active * fiber + 0.0003 * elapsed
            run.append(elapsed, epoch + elapsed, counts, counts, od, np.zeros_like(od), {})
        for elapsed, active in ((90, 60), (180, 120)):
            reference = 0.001 * active * fiber + 0.0003 * elapsed
            run.add_blank(elapsed, [dict(ch1=counts, ch2=counts, metadata={"utc_s": epoch + elapsed})], reference)
        self.path = run.path
        self.run = read_fricke_run(self.path)

    def calculate(self, **overrides):
        options = dict(volume_ml=self.run.volume_ml, diameter_mm=self.run.diameter_mm, path_mm=self.run.path_mm,
                       irradiated_depth_mm=10.0, intervals_s=self.run.recorded_intervals_s)
        options.update(overrides)
        return calculate_dose_rate(self.run, **options)

    def test_recovers_both_rates_after_drift_and_off_periods(self):
        before = self.path.read_bytes()
        result = self.calculate()
        self.assertEqual(self.run.recorded_intervals_s, ((10, 70), (110, 170)))
        self.assertEqual(len(result.exposure_min), 10)
        self.assertAlmostEqual(result.window_volume_ml, 0.16 * np.pi)
        for fit in (result.direct, result.mcr):
            self.assertAlmostEqual(fit.mean_gy_min, 0.04 * 276)
            self.assertAlmostEqual(fit.window_gy_min, 0.04 * 276 * 2 / (0.16 * np.pi))
        self.assertEqual(self.path.read_bytes(), before)

    def test_path_and_window_geometry_have_separate_effects(self):
        result = self.calculate(path_mm=5.0, irradiated_depth_mm=5.0, volume_ml=3.0)
        self.assertAlmostEqual(result.mcr.mean_gy_min, 0.04 * 552)
        self.assertAlmostEqual(result.mcr.window_gy_min, 0.04 * 552 * 3 / (0.08 * np.pi))
        with self.assertRaisesRegex(ValueError, "window volume exceeds"):
            self.calculate(volume_ml=0.1)

    def test_missing_final_reference_and_interrupted_timeline(self):
        with h5py.File(self.path, "r+") as file:
            file["entry/irradiation"].attrs["dose_unknown_after_s"] = 100
            del file["entry/blanks/00000002"]
        self.run = read_fricke_run(self.path)
        self.assertEqual(self.run.recorded_intervals_s, ())
        self.assertIn("interrupted", self.run.timing_issue)
        intervals = ((10, 70), (110, 170))
        self.assertEqual(len(self.calculate(intervals_s=intervals).exposure_min), 5)
        self.assertEqual(len(self.calculate(intervals_s=intervals, hold_last_reference=True).exposure_min), 10)
        with self.assertRaisesRegex(ValueError, "non-overlapping"):
            self.calculate(intervals_s=((10, 75), (70, 170)))

    def test_insufficient_or_invalid_spectra_have_actionable_errors(self):
        original = self.run
        for options, error in (
            ({"diameter_mm": 0}, "positive sample volume"),
            ({"intervals_s": ()}, "at least one source-on interval"),
            ({"intervals_s": ((300, 360),)}, "No spectra"),
            ({"intervals_s": ((20, 31),)}, "Too few valid 304"),
        ):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, error):
                self.calculate(**options)
        for keep, baseline, error in (
            (original.wavelengths_nm < 780, True, "lack a 790-810"),
            (original.wavelengths_nm >= 308, False, "bracket 304"),
        ):
            self.run = replace(original, wavelengths_nm=original.wavelengths_nm[keep],
                               od=original.od[:, keep], reference_od=original.reference_od[:, keep])
            with self.assertRaisesRegex(ValueError, error):
                self.calculate(baseline=baseline)


if __name__ == "__main__":
    unittest.main()
