"""Numerical contracts of the OD DAT and stitching boundaries."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
from treatment_od_stitching import TreatmentODStitching


@pytest.mark.parametrize("transpose", [False, True])
def test_dat_axis_order_keeps_wavelength_rows(tmp_path, transpose):
    path = tmp_path / "scan.dat"
    data = np.array([[1.25, 2], [-3, 4], [5, 6]])
    table = TreatmentODStitching._build_od_dat_table(data, [540, 520, 510], [-2, 3])
    np.savetxt(path, table.T if transpose else table)
    result = TreatmentODStitching._read_od_dat(path)
    np.testing.assert_array_equal(result["wavelengths"], [540, 520, 510])
    np.testing.assert_array_equal(result["timedelays"], [-2, 3])
    np.testing.assert_array_equal(result["data"], data)


def test_dat_rejects_nonmonotonic_wavelengths(tmp_path):
    path = tmp_path / "invalid.dat"
    np.savetxt(path, [[0, -1], [550, 2], [540, 3], [560, 4]])
    with pytest.raises(ValueError, match="wavelength axis must be monotonic"):
        TreatmentODStitching._read_od_dat(path)


@pytest.mark.parametrize(("offset", "expected"), [
    (-3, [3, 3, 3]), (-1, [2, 3, 3]), (0, [1, 2, 3]), (1, [1, 1, 2]), (4, [1, 1, 1]),
])
def test_shift_repeats_nearest_edge_without_wrapping(offset, expected):
    original = np.array([[1, 2, 3], [-1, -2, -3]])
    shifted = TreatmentODStitching._shift_od_delay_axis(original, offset)
    np.testing.assert_array_equal(shifted, [expected, -np.array(expected)])
    np.testing.assert_array_equal(original[0], [1, 2, 3])


def test_stitch_uses_finer_grid_and_interpolates_each_delay_independently(tmp_path):
    service = TreatmentODStitching()
    for name, waves, values in [
        ("blue", [400, 410, 420], [[1, 2], [3, 6], [5, 10]]),
        ("red", [410, 415, 420, 425], [[7, 0], [8, 2], [9, 4], [10, 6]]),
    ]:
        np.savetxt(tmp_path / name, service._build_od_dat_table(values, waves, [-2, 5]))
    result = service.build_od_stitch(tmp_path / "red", tmp_path / "blue")
    np.testing.assert_array_equal(result["stitched"]["wavelengths"], [400, 410, 415, 420, 425])
    np.testing.assert_array_equal(result["stitched"]["data"], [[1, 2], [5, 3], [6, 5], [7, 7], [10, 6]])


def test_regions_use_nearest_delay_and_integrate_in_wavelength_units():
    indices = TreatmentODStitching._delay_region_indices(
        np.array([-1, 0, 3, 9]), [{"start": 2, "end": 1.8}, {"start": 0, "end": -1}],
    )
    np.testing.assert_array_equal(indices, [0, 1, 2])
    profile = TreatmentODStitching._integrated_wavelength_profile(
        np.array([400, 402, 409]), np.array([[1, 2], [3, 6], [5, 10]]), np.array([True, True, True]),
    )
    np.testing.assert_array_equal(profile, [32, 64])
