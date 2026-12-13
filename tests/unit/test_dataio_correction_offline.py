from dataclasses import replace
from io import BytesIO
from pathlib import Path
import runpy
import sys
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import pytest

from utilities.dataio import ASCIIOpener
from utilities.dataio import laser_shot_correction as shots
from utilities.dataio import measurement_correction as measurement
from utilities.dataio import temporal_outlier_correction as temporal


WAVELENGTHS = np.array([500.0, 550.0, 600.0])


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"detection_band_nm": (600, 500)}, "finite increasing pair"),
        ({"min_signal_counts": np.inf}, "finite and non-negative"),
        ({"averaging": "median"}, "Unknown averaging mode"),
        ({"ratio_policy": "signed"}, "Unknown ratio policy"),
        ({"background_mode": "unknown"}, "Unknown background mode"),
    ],
)
def test_raw_config_rejects_ambiguous_reduction(kwargs, message):
    with pytest.raises(ValueError, match=message):
        shots.CorrectionConfig(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"detection_band_nm": (500, 500)}, "finite and increasing"),
        ({"min_excursion_od": 0}, "finite and positive"),
    ],
)
def test_paired_outlier_config_rejects_invalid_spectral_cutoff(kwargs, message):
    with pytest.raises(ValueError, match=message):
        shots.PairedOutlierConfig(**kwargs)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Empty RAW file"),
        ("500 600 550\n", "finite and strictly increasing"),
        ("500 550 600\nS_1\nS_2", "Nested delay block at line 3"),
        ("500 550 600\nS_nan\n", "Non-finite RAW delay"),
        ("500 550 600\n1 2 3\n", "Spectrum outside delay block at line 2"),
        ("500 550 600\n \n", "No RAW delay blocks"),
    ],
)
def test_raw_parser_fails_before_interpreting_broken_delay_blocks(text, message):
    with pytest.raises(ValueError, match=message):
        shots.parse_legacy_raw(text)


def make_raw_text():
    spectra = [5, 10, 105, 210, 105, 110]
    block = "\n".join(f"{signal} {signal} {signal}" for signal in spectra)
    return f"500 550 600\nS_0\n{block}\nE_\nS_3\n{block}\nE_\n"


def make_archive():
    stream = BytesIO()
    with ZipFile(stream, mode="w") as archive:
        archive.writestr("experiment/01.RAW", make_raw_text())
        archive.writestr("experiment/notes.txt", "Synthetic acquisition")
    return stream.getvalue()


def test_zip_only_accepts_named_raw_member():
    payload = make_archive()

    with pytest.raises(ValueError, match="Selected RAW member does not exist"):
        shots.load_legacy_zip(payload, raw_member="experiment/notes.txt")

    scan = shots.load_legacy_zip(payload, raw_member="experiment/01.RAW")
    assert scan.source_name == "experiment/01.RAW"
    np.testing.assert_array_equal(scan.delays_ps, [0, 3])
    assert [block.shape for block in scan.blocks] == [(6, 1, 3), (6, 1, 3)]


def test_measurement_zip_exports_corrected_channels_and_round_trips_dat(tmp_path):
    result = measurement.correct_legacy_zip(make_archive())
    path = tmp_path / "corrected.dat"

    result.write_dat(path)

    restored, error = ASCIIOpener().read_map(path)
    assert error == ""
    np.testing.assert_array_equal(restored.wavelengths, WAVELENGTHS)
    np.testing.assert_array_equal(restored.timedelays, [0, 3])
    np.testing.assert_allclose(restored.data, np.full((3, 2), np.log10(2)))
    np.testing.assert_array_equal(result.valid_shot_counts, [1, 1])
    assert result.to_payload()["audit"]["missing_values_filled"] == 0


def test_measurement_correction_can_run_as_standalone_module(monkeypatch):
    path = Path(measurement.__file__)
    monkeypatch.syspath_prepend(str(path.parent))
    with patch.dict(sys.modules):
        namespace = runpy.run_path(str(path))
        result = namespace["correct_legacy_zip"](make_archive())
    np.testing.assert_allclose(result.od, np.log10(2))


def test_raw_block_and_scan_geometry_are_checked_before_reduction():
    scan = shots.parse_legacy_raw(make_raw_text())
    block = scan.blocks[0]
    with pytest.raises(ValueError, match="Expected raw shape"):
        shots.correct_block(block[:, 0], WAVELENGTHS)
    with pytest.raises(ValueError, match="finite wavelength vector"):
        shots.correct_block(block, np.array([500, 550, np.nan]))
    with pytest.raises(ValueError, match="Exclusion reason must be a nonempty string"):
        shots.correct_block(block, WAVELENGTHS, excluded_shots=[True], exclusion_reason="")
    with pytest.raises(ValueError, match="blocks does not match delays"):
        shots.correct_scan(replace(scan, delays_ps=np.array([0])))
    with pytest.raises(ValueError, match="pulse monitor vectors does not match delays"):
        shots.correct_scan(scan, pulse_present=[[True]])

    corrected = shots.correct_block(block, WAVELENGTHS)
    with pytest.raises(ValueError, match="vector must match paired-shot OD"):
        shots.detect_paired_od_outliers(corrected, WAVELENGTHS[:2])
    with pytest.raises(ValueError, match="outlier band needs at least three wavelengths"):
        shots.detect_paired_od_outliers(corrected, [350, 500, 550])


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([[0, 0]], "shape does not match DAT axes"),
        (np.full((3, 2), np.inf), "Infinity cannot be exported"),
    ],
)
def test_invalid_dat_is_rejected_before_authoring(tmp_path, data, message):
    path = tmp_path / "corrected.dat"
    path.write_text("unchanged", encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        shots.write_dat(path, WAVELENGTHS, [0, 2], data)
    assert path.read_text(encoding="utf-8") == "unchanged"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"unstable_sigma_multiplier": 9}, "cannot exceed normal multiplier"),
        ({"min_fractional_excursion": 1.0}, "Fractional excursion"),
        ({"min_noise_samples": 2}, "three noise samples"),
        ({"protected_delay_intervals_ps": ((3, 2),)}, "Protected intervals"),
    ],
)
def test_temporal_outlier_configuration_rejects_invalid_detection(kwargs, message):
    with pytest.raises(ValueError, match=message):
        temporal.OutlierConfig(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"detection_band_nm": (750, 450)}, "increasing band"),
        ({"detection_band_nm": (450, 510)}, "at least three wavelengths"),
        ({"spread_ratio": 1}, "ratio > 1"),
        ({"neighbor_radius": 0}, "Neighbor limits must be positive"),
    ],
)
def test_repeat_detector_validates_spectral_and_neighbor_parameters(kwargs, message):
    with pytest.raises(ValueError, match=message):
        temporal.detect_unstable_repeats([np.zeros((2, 3))], WAVELENGTHS, **kwargs)


def test_repeat_detector_rejects_transposed_shots():
    with pytest.raises(ValueError, match="Shot OD block must have shape"):
        temporal.detect_unstable_repeats([np.zeros((3, 2))], WAVELENGTHS)


@pytest.mark.parametrize(
    ("delays", "od", "policy", "message"),
    [
        ([0, 0], [[0, np.nan]], "nearest", "strictly increasing"),
        ([0, 2], [[0]], "nearest", "Expected OD shape"),
        ([0, 2], [[0, np.nan]], "linear", "Unknown boundary policy"),
    ],
)
def test_neighbor_fill_refuses_ambiguous_coordinates(delays, od, policy, message):
    with pytest.raises(ValueError, match=message):
        temporal.fill_missing_neighbors(delays, od, edge_policy=policy)
