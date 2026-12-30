"""Numerics, bounded rows and no-replace semantics for automatic VD2 DATs."""

import io
import sys
from pathlib import Path

import h5py
import numpy as np
import pytest
from utilities.dataio.detector_dat import DetectorTable

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))

import vd2_fluorescence as fluo
import vd2_publication


@pytest.mark.parametrize("precision", ["%.4f", "%.12g", "%.17g"])
@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_chunk_formats_match_numpy_for_detector_extremes(precision, dtype, monkeypatch):
    rng = np.random.default_rng(42)
    data = rng.standard_normal((27, 21)).astype(dtype).T
    data[2, :6] = [
        -0.0,
        np.inf,
        -np.inf,
        np.nan,
        np.finfo(dtype).tiny,
        np.finfo(dtype).max,
    ]
    waves, delays = np.arange(21.0)[::-1], np.linspace(-1, 2, 27)
    monkeypatch.setattr(DetectorTable, "BLOCK_BYTES", 768)
    table = DetectorTable(waves, delays, data)
    expected = np.empty(table.shape)
    expected[0] = np.r_[0, delays]
    expected[1:, 0] = waves
    expected[1:, 1:] = data
    reference, result = io.StringIO(), io.StringIO()
    np.savetxt(reference, expected, delimiter="\t", fmt=precision)
    table.write(result, precision)
    assert reference.getvalue() == result.getvalue()
    assert max(block.nbytes for block in table._blocks()) <= table.BLOCK_BYTES


def fluorescence(root):
    folder = root / "PS"
    folder.mkdir()
    source = folder / "signal.h5"
    with h5py.File(source, "w") as h:
        h.create_group("metadata").attrs["phase"] = "FLUORESCENCE"
        h["wavelengths"] = 400 + np.arange(40, dtype=float)
        h["timedelays"] = np.linspace(-2, 1, 19)
        h["timedelays"].attrs["unit"] = "ns"
        h["fluorescence/corrected"] = np.random.default_rng(50).normal(size=(40, 19))
    return source


def test_fluorescence_retry_verifies_existing_dat_without_writing(
    tmp_path, monkeypatch
):
    source = fluorescence(tmp_path)
    monkeypatch.setattr(DetectorTable, "BLOCK_BYTES", 512)
    target = Path(fluo.export_map(tmp_path, "PS", source))
    with h5py.File(source) as h:
        expected = np.empty((41, 20))
        expected[0] = np.r_[0, h["timedelays"][:] * 1e-3]
        expected[1:, 0] = h["wavelengths"][:]
        expected[1:, 1:] = h["fluorescence/corrected"][:]
    reference = tmp_path / "numpy.dat"
    np.savetxt(reference, expected, delimiter="\t", fmt="%.17g")
    assert target.read_bytes() == reference.read_bytes()
    monkeypatch.setattr(fluo, "new_artifact", lambda *_: pytest.fail("unwanted write"))
    assert fluo.export_map(tmp_path, "PS", source) == str(target)
    target.write_bytes(b"# legacy DAT\n" + reference.read_bytes().replace(b"\t", b"  "))
    assert fluo.export_map(tmp_path, "PS", source) == str(target)


@pytest.mark.parametrize("corruption", ["truncated", "extra", "invalid", "changed"])
def test_fluorescence_detects_late_dat_damage(tmp_path, monkeypatch, corruption):
    source = fluorescence(tmp_path)
    monkeypatch.setattr(DetectorTable, "BLOCK_BYTES", 512)
    target = Path(fluo.export_map(tmp_path, "PS", source))
    content = target.read_bytes().splitlines(keepends=True)
    if corruption == "truncated":
        content.pop()
    elif corruption == "extra":
        content.append(content[-1])
    elif corruption == "invalid":
        content[-1] = b"bad row\n"
    else:
        content[-1] = content[-2]
    damaged = b"".join(content)
    target.write_bytes(damaged)
    with pytest.raises(ValueError, match="already exists"):
        fluo.export_map(tmp_path, "PS", source)
    assert target.read_bytes() == damaged


@pytest.mark.parametrize("identical", [True, False])
def test_fluorescence_competing_writer_is_verified(tmp_path, monkeypatch, identical):
    source = fluorescence(tmp_path)
    target = tmp_path / "PS_fluo.dat"

    def compete(staged, destination):
        destination.write_bytes(staged.read_bytes() if identical else b"previous")
        raise FileExistsError

    monkeypatch.setattr(vd2_publication, "publish_new", compete)
    if identical:
        assert fluo.export_map(tmp_path, "PS", source) == str(target)
    else:
        with pytest.raises(ValueError, match="already exists"):
            fluo.export_map(tmp_path, "PS", source)
        assert target.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".vd2-publish-*"))


def test_invalid_fluorescence_values_never_reach_disk(tmp_path, monkeypatch):
    source = fluorescence(tmp_path)
    with h5py.File(source, "r+") as h:
        h["fluorescence/corrected"][-1, -1] = np.nan
    monkeypatch.setattr(fluo, "new_artifact", lambda *_: pytest.fail("unwanted write"))
    with pytest.raises(ValueError, match="Invalid fluorescence"):
        fluo.export_map(tmp_path, "PS", source)
