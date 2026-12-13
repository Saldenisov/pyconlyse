from importlib.machinery import SourceFileLoader
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import h5py
import numpy as np
import pytest

from utilities import dataio
from utilities.dataio import ASCIIOpener, H5Opener
from utilities.dataio.opener import Opener
from utilities.errors.myexceptions import NoSuchFileType


@pytest.mark.parametrize("h5_module", [None, ModuleType("h5py")], ids=["uninstalled", "no-file-api"])
def test_ascii_registration_survives_missing_hdf5(monkeypatch, h5_module):
    monkeypatch.setitem(sys.modules, "h5py", h5_module)
    module = ModuleType("test_optional_h5")
    module.__package__ = dataio.__name__
    SourceFileLoader(module.__name__, dataio.__file__).exec_module(module)
    namespace = vars(module)
    assert namespace["H5Opener"] is None
    assert ".h5" not in namespace["OPENER_ACCRODANCE"]
    assert namespace["OPENER_ACCRODANCE"][".dat"].value == "ASCII"
    assert namespace["OPENER_ACCRODANCE"][".his"].value == "Hamamatsu"


def test_dat_skips_one_legacy_header_and_reuses_cached_axes(tmp_path):
    path = tmp_path / "synthetic.dat"
    path.write_text(
        "legacy instrument export\n0 -2 0 2\n475 8 9 10\n510 11 12 13\n",
        encoding="utf-8",
    )
    opener = ASCIIOpener()
    assert opener.fill_critical_info(path) == (True, "")
    measurement, error = opener.read_map(path)
    assert error == ""
    np.testing.assert_array_equal(measurement.data, [[8, 9, 10], [11, 12, 13]])
    np.testing.assert_array_equal(measurement.wavelengths, [475, 510])
    np.testing.assert_array_equal(measurement.timedelays, [-2, 0, 2])

    other = ASCIIOpener()
    maps = list(other.give_all_maps(path))
    assert len(maps) == 1
    np.testing.assert_array_equal(maps[0].data, measurement.data)
    progress = Mock()
    np.testing.assert_array_equal(other.average_map(path, progress), measurement.data)
    progress.assert_called_once_with(1, 1)


def test_dat_nonfinite_axis_samples_do_not_count_as_wavelengths(tmp_path):
    path = tmp_path / "synthetic.dat"
    path.write_text("0 NaN NaN\n450 1 2\n600 3 4\n", encoding="utf-8")
    measurement, error = ASCIIOpener().read_map(path)
    assert error == ""
    np.testing.assert_array_equal(measurement.wavelengths, [450, 600])
    assert np.isnan(measurement.timedelays).all()


@pytest.mark.parametrize("suffix", [".raw", ".txt"])
def test_ascii_metadata_rejects_unsupported_formats(tmp_path, suffix):
    path = tmp_path / f"synthetic{suffix}"
    path.write_text("0 1\n500 3\n", encoding="utf-8")
    with pytest.raises(Exception, match="Do not know how to handle"):
        ASCIIOpener().read_critical_info(path)


def test_ascii_malformed_map_surfaces_parser_error_without_caching(tmp_path):
    path = tmp_path / "synthetic.dat"
    path.write_text("legacy header\n0 1\n500 bad\n", encoding="utf-8")
    opener = ASCIIOpener()
    result, error = opener.read_map(path)
    assert result is False
    assert "could not convert string" in error
    assert path not in opener.paths
    with pytest.raises(ValueError, match="could not convert string"):
        opener.average_map(path)
    with pytest.raises(StopIteration) as exhausted:
        next(opener.give_all_maps(path))
    assert exhausted.value.value == (False, error)


def test_opener_bounds_metadata_cache_without_replacing_duplicate():
    opener = Opener()
    for number in range(102):
        path = Path(f"synthetic-{number}.dat")
        opener.add_critical_info(SimpleNamespace(file_path=path, number_maps=number))

    assert len(opener.paths) == 101
    first = Path("synthetic-0.dat")
    opener.add_critical_info(SimpleNamespace(file_path=first, number_maps=999))
    assert opener.paths[first].number_maps == 0
    assert opener.paths[Path("synthetic-101.dat")].number_maps == 101


def test_opener_missing_input_is_rejected_before_metadata_access(tmp_path):
    opener = ASCIIOpener()
    with pytest.raises(FileExistsError):
        opener.fill_critical_info(tmp_path / "absent.dat")
    with pytest.raises(NoSuchFileType):
        opener.fill_critical_info(tmp_path / "unsupported.csv")
    assert not opener.paths


def make_h5(path, *, frames=None, description=None, original_measurements=None, selection=None):
    if frames is None:
        frames = np.arange(12).reshape(2, 2, 3)
    with h5py.File(path, "w") as archive:
        archive["wavelengths"] = [450, 550]
        archive["timedelays"] = [-1, 0, 2]
        archive["raw_data"] = frames
        metadata = archive.create_group("metadata")
        if description is not None:
            metadata.attrs["description"] = description
        if original_measurements is not None:
            metadata.attrs["original_measurements"] = original_measurements
        if selection is not None:
            selection_group = archive.create_group("map_selection")
            if len(selection):
                selection_group["included"] = selection
    return frames


@pytest.mark.parametrize("selection", [[], [False]], ids=["no-dataset", "bad-length"])
def test_h5_invalid_selection_keeps_all_original_maps(tmp_path, selection, caplog):
    path = tmp_path / "synthetic.h5"
    frames = make_h5(path, selection=selection)
    opener = H5Opener()

    np.testing.assert_array_equal(opener.average_map(path), frames.mean(axis=0))
    maps = list(opener.give_all_maps(path))
    assert [measurement.original_index for measurement in maps] == [0, 1]
    if selection:
        assert "ignoring malformed map_selection/included" in caplog.text
    else:
        assert "map_selection" not in caplog.text


def test_h5_all_excluded_can_be_read_only_with_explicit_override(tmp_path):
    path = tmp_path / "synthetic.h5"
    frames = make_h5(path, selection=[False, False])
    opener = H5Opener()

    assert list(opener.give_all_maps(path)) == []
    with pytest.raises(ValueError, match="selection excludes every map"):
        opener.average_map(path)
    np.testing.assert_array_equal(opener.average_map(path, include_excluded=True), frames.mean(axis=0))


def test_h5_compacted_legacy_file_cannot_recover_discarded_frames(tmp_path):
    path = tmp_path / "synthetic.h5"
    frames = make_h5(path, original_measurements=4)
    with h5py.File(path, "r+") as archive:
        archive["metadata"].attrs["kept_indices"] = [0, 3]
    opener = H5Opener()

    np.testing.assert_array_equal(opener.average_map(path), frames.mean(axis=0))
    with pytest.raises(ValueError, match="does not contain all original maps"):
        opener.average_map(path, include_excluded=True)

    assert [measurement.original_index for measurement in opener.give_all_maps(path)] == [0, 3]


def test_h5_legacy_description_decodes_fixed_length_bytes(tmp_path):
    path = tmp_path / "synthetic.h5"
    description = np.bytes_(b'Former export,ScalingYUnit="ns",Detector=2')
    make_h5(path, description=description)
    opener = H5Opener()

    measurement, error = opener.read_map(path)

    assert error == ""
    assert measurement.time_scale == "ns"
    assert measurement.comments == description.decode()


def test_h5_metadata_handles_scalar_and_rejects_multivalued_units(tmp_path):
    path = tmp_path / "synthetic.h5"
    make_h5(path)
    opener = H5Opener()
    with h5py.File(path, "r+") as archive:
        archive["metadata"].attrs["time_scale"] = np.array([b"ms"])
    assert opener.read_critical_info(path).scaling_yunit == "ms"

    with h5py.File(path, "r+") as archive:
        archive["metadata"].attrs["time_scale"] = np.array([b"ms", b"us"])
    with pytest.raises(ValueError, match="truth value of an array"):
        opener.read_critical_info(path)


def test_h5_flat_slice_carries_raw_payload_with_error_log(tmp_path, caplog):
    path = tmp_path / "synthetic.h5"
    frames = make_h5(path, frames=np.arange(12).reshape(2, 6))

    measurement, error = H5Opener().read_map(path, 1)

    assert error == ""
    np.testing.assert_array_equal(measurement.data, frames[1])
    assert "expected 2D data slice but got shape (6,)" in caplog.text


def test_h5_corrupt_file_returns_failed_average_and_enumeration(tmp_path):
    path = tmp_path / "damaged.h5"
    path.write_bytes(b"not HDF5")
    opener = H5Opener()

    assert opener.average_map(path) is False
    with pytest.raises(StopIteration) as exhausted:
        next(opener.give_all_maps(path))
    ok, detail = exhausted.value.value
    assert not ok
    assert "file signature not found" in detail
    assert path not in opener.paths

    with pytest.raises(NoSuchFileType):
        opener.read_critical_info(path.with_suffix(".raw"))
