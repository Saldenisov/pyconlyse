"""Bounded axis reads and equivalent OD selections across Gamma HDF5 versions."""

import unittest

import h5py
import numpy as np

from avantes_run_view import _time_selection, read_od_view


class RunViewMemoryTests(unittest.TestCase):
    def test_zoom_bounds_do_not_load_the_full_time_axis(self):
        class Axis:
            times = np.arange(120001) // 2

            def __len__(self):
                return len(self.times)

            def __getitem__(self, selection):
                block = self.times[selection]
                if len(block) > 4096:
                    raise AssertionError("Read outside the bounded time search")
                return block

        axis = Axis()
        committed = len(axis) - 25
        for limits in (None, (1234, 51223), (15600, 15600), (1e6, 2e6), (19, 3), (-50, 90000)):
            selection = _time_selection(axis, committed, limits, 240)
            expected = axis.times[:committed]
            if limits is not None:
                expected = expected[(expected >= limits[0]) & (expected <= limits[1])]
            stride = max(1, (len(expected) + 239) // 240)
            np.testing.assert_array_equal(axis[selection], expected[::-stride][::-1])

    def test_v1_v2_subsets_keep_last_committed_time_and_pad_missing_values(self):
        for version in (1, 2):
            with self.subTest(version=version), h5py.File(
                "view-memory.h5", "w", driver="core", backing_store=False,
            ) as file:
                rows = file.create_group("measurements" if version == 1 else "entry/acquisition")
                rows.attrs["committed_rows"] = 10000
                rows["time_s" if version == 1 else "time"] = np.arange(10003, dtype=float)
                file["wavelength_nm/ch1" if version == 1 else "entry/od_live/wavelength"] = [301., 302.]
                signal = "measurements/od_raw" if version == 1 else "entry/od_live/od"
                blank = file.create_group("blanks/00000000" if version == 1 else "entry/blanks/00000000")
                if version == 1:
                    blank.attrs["initial"] = True
                    blank["od_raw"] = [0.2, 0.3]
                else:
                    blank["initial"] = True
                    blank["od"] = [0.2, 0.3]
                file[signal] = np.full((9999, 2), 0.5, dtype=np.float32)
                _, values, times = read_od_view(file, version, "od_vs_blank", None, 240)
                self.assertEqual(times[-1], 9999)
                self.assertLessEqual(len(times), 240)
                self.assertTrue(times.flags.owndata)
                np.testing.assert_array_equal(values[0], [0.3, 0.2])
                self.assertTrue(np.isnan(values[-1]).all())
                _, values, times = read_od_view(file, version, "od_vs_blank", (90, 122), 1)
                np.testing.assert_array_equal(times, [122])
                np.testing.assert_array_equal(values, [[0.3, 0.2]])
                np.testing.assert_array_equal(file[signal][122], [0.5, 0.5])
                _, empty, times = read_od_view(file, version, "od_raw", (12001, 13000), 5)
                self.assertEqual(empty.shape, (0, 2))
                self.assertEqual(times.size, 0)
