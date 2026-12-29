"""VD2 pair calculations and frame ownership without devices or network I/O."""

import importlib
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest


@pytest.fixture
def paired(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "web/backend")
    )
    return importlib.import_module("vd2_paired_acquisition")


@pytest.fixture
def dark_file(paired, tmp_path, monkeypatch):
    storage = importlib.import_module("vd2_paired_storage")
    path = tmp_path / "bruit.h5"
    artifact = {"id": "test"}

    def select(root, sample, reuse, *, compatible):
        assert compatible(artifact)
        return artifact

    monkeypatch.setattr(storage, "select_dark_artifact", select)
    monkeypatch.setattr(storage, "artifact_file", lambda *_: path)

    def make(n):
        data = np.random.default_rng(42).uniform(2, 200, (n, 19, 13))
        with h5py.File(path, "w") as handle:
            handle["raw_data"] = data
            handle["wavelengths"] = np.linspace(300, 700, 19)
            handle["timedelays"] = np.arange(13)
            handle.create_group("metadata")
        return data

    return make


def _request(paired, *, spectral=True, precision=True, band=True):
    return SimpleNamespace(
        mode="precision" if precision else "fixed",
        method=paired.SPECTRAL_METHOD if spectral else "mean_pair_od",
        band=object() if band else None,
        roi=None,
        sample_name="test",
        reuse_bruit="latest",
    )


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("precision", [True, False])
@pytest.mark.parametrize("spectral", [True, False])
def test_dark_block_retention_is_independent_of_reduction_order(
    paired, dark_file, tmp_path, direct, precision, spectral
):
    data = dark_file(37)
    run = paired.PairedAcquisition()
    request = _request(paired, spectral=spectral, precision=precision)
    dark = run._load_dark(tmp_path, request, bool, direct=direct)
    n = 16 if precision or not direct else 1
    expected = np.zeros(data.shape[1:])
    blocks = []
    for i in range(n):
        start = i * (len(data) // n)
        end = (i + 1) * (len(data) // n) if i + 1 < n else len(data)
        part = np.zeros_like(expected)
        for offset in range(start, end, 4):
            part += data[offset : min(end, offset + 4)].sum(axis=0)
        expected += part
        if n > 1 and not spectral:
            blocks.append(part / (end - start))
    assert dark.image.tobytes() == (expected / len(data)).tobytes()
    assert len(dark.roi_blocks) == len(blocks)
    for saved, reference in zip(dark.roi_blocks, blocks):
        assert saved.tobytes() == reference.tobytes()
        assert not np.shares_memory(saved, dark.image)


def test_precision_roi_keeps_only_subregions(paired, dark_file, tmp_path):
    detector = importlib.import_module("vd2_paired_analysis")
    data = dark_file(8)
    request = _request(paired, spectral=False, band=False)
    request.roi = detector.DetectorROI(2, 11, 3, 5, 19, 13)
    run = paired.PairedAcquisition()
    dark = run._load_dark(tmp_path, request, bool, direct=True)
    assert len(dark.roi_blocks) == 4
    for i, block in enumerate(dark.roi_blocks):
        expected = data[2 * i : 2 * i + 2].mean(0)[request.roi.slices]
        np.testing.assert_array_equal(block, expected)
        assert block.flags.owndata


def test_spectral_dark_still_rejects_short_invalid_or_cancelled_input(
    paired, dark_file, tmp_path
):
    run = paired.PairedAcquisition()
    dark_file(7)
    with pytest.raises(ValueError, match="eight"):
        run._load_dark(tmp_path, _request(paired), bool, direct=True)
    with pytest.raises(ValueError, match="eight"):
        run._load_dark(tmp_path, _request(paired, precision=False), bool, direct=False)
    dark_file(8)
    with h5py.File(tmp_path / "bruit.h5", "r+") as handle:
        handle["raw_data"][4, 3, 2] = np.nan
    with pytest.raises(ValueError, match="invalid detector"):
        run._load_dark(tmp_path, _request(paired), bool, direct=True)
    run._stop.set()
    assert run._load_dark(tmp_path, _request(paired), bool, direct=True) is None
