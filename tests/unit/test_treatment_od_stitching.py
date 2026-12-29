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


@pytest.mark.parametrize("reverse_left", [False, True])
@pytest.mark.parametrize("reverse_right", [False, True])
def test_stitch_fit_preview_and_save_are_independent_of_wavelength_order(
    tmp_path, reverse_left, reverse_right,
):
    service = TreatmentODStitching()
    blue, red = tmp_path / "blue.dat", tmp_path / "red.dat"
    delays = [1.0, -2.0]

    def spectrum(waves):
        return np.column_stack([(waves - 400) / 10000, (700 - waves) / 15000])

    for path, start, reverse in [(blue, 400, reverse_left), (red, 500, reverse_right)]:
        waves = np.arange(start, start + 201, 50)
        if reverse:
            waves = waves[::-1]
        data = spectrum(waves) if path == blue else spectrum(waves) / 2
        table = service._build_od_dat_table(data, waves, delays)
        np.savetxt(path, table if path == blue else table.T)
    originals = [path.read_bytes() for path in (blue, red)]

    fit = service.fit_od_stitch_right_scale(red, blue)
    assert fit["right_scale"] == pytest.approx(2)
    assert fit["rmse"] == pytest.approx(0)
    preview = service.preview_od_stitch(red, blue, right_scale=fit["right_scale"])
    for key, start, end in [("left", 400, 600), ("right", 500, 700), ("stitched", 400, 700)]:
        waves = np.arange(start, end + 1, 50)
        np.testing.assert_array_equal(preview[key]["x"], waves)
        np.testing.assert_array_equal(preview[key]["y"], delays)
        np.testing.assert_allclose(preview[key]["z"], spectrum(waves).T)
    assert preview["spectra"][0]["left_overlap"] == preview["spectra"][0]["right_overlap"]

    output = tmp_path / "stitched.dat"
    service.stitch_od_dat_files(red, blue, output, right_scale=fit["right_scale"])
    saved = service._read_od_dat(output)
    np.testing.assert_array_equal(saved["wavelengths"], preview["stitched"]["x"])
    np.testing.assert_array_equal(saved["timedelays"], preview["stitched"]["y"])
    np.testing.assert_array_equal(saved["data"].T, preview["stitched"]["z"])
    assert [path.read_bytes() for path in (blue, red)] == originals


def test_stitched_dat_preserves_nearby_wavelengths_in_ascii_reader(tmp_path):
    from utilities.dataio import ASCIIOpener

    service = TreatmentODStitching()
    blue, red, output = (tmp_path / name for name in ("blue.dat", "red.dat", "out.dat"))
    np.savetxt(blue, [[0, 1], [500, 3], [400.0002, 2], [400.0001, 1]])
    np.savetxt(red, [[0, 1], [500, 3], [600, 4]])
    service.stitch_od_dat_files(blue, red, output)

    scan, _ = ASCIIOpener().read_map(output)
    np.testing.assert_array_equal(scan.wavelengths, [400.0001, 400.0002, 500, 600])
    np.testing.assert_array_equal(scan.data[:, 0], [1, 2, 3, 4])


@pytest.mark.parametrize("waves", [
    [500, 500, 550], [550, 500, 500], [500, 550, 540],
    [500, np.nan, 550], [500, 550, np.inf], [-np.inf, 500, 550],
    [500, "invalid", 550],
])
def test_stitch_rejects_bad_wavelengths_with_file_name_before_saving(tmp_path, waves):
    good, bad = tmp_path / "valid.dat", tmp_path / "broken.dat"
    output = tmp_path / "stitched.dat"
    np.savetxt(good, [[0, 1], [400, 1], [500, 2], [600, 3]])
    bad.write_text("0 1\n" + "".join(f"{wave} 1\n" for wave in waves))
    with pytest.raises(ValueError, match="broken[.]dat"):
        TreatmentODStitching().stitch_od_dat_files(good, bad, output)
    assert not output.exists()


def test_regions_use_nearest_delay_and_integrate_in_wavelength_units():
    indices = TreatmentODStitching._delay_region_indices(
        np.array([-1, 0, 3, 9]), [{"start": 2, "end": 1.8}, {"start": 0, "end": -1}],
    )
    np.testing.assert_array_equal(indices, [0, 1, 2])
    profile = TreatmentODStitching._integrated_wavelength_profile(
        np.array([400, 402, 409]), np.array([[1, 2], [3, 6], [5, 10]]), np.array([True, True, True]),
    )
    np.testing.assert_array_equal(profile, [32, 64])
