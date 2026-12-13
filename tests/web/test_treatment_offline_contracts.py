"""Treatment recovery and file-cache contracts using test-owned synthetic data."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest


@pytest.fixture
def treatment(monkeypatch):
    backend = Path(__file__).resolve().parents[2] / "web" / "backend"
    monkeypatch.syspath_prepend(str(backend))
    import treatment_service

    return treatment_service


@pytest.fixture
def service(treatment):
    return treatment.TreatmentDataService()


@pytest.fixture
def cache(tmp_path, monkeypatch):
    from web.backend import treatment_file_cache

    monkeypatch.setenv("PYCONLYSE_TREATMENT_CACHE_DIR", str(tmp_path / "cache"))
    return treatment_file_cache


def test_cache_defaults_on_invalid_config_and_rejects_unresolvable_path(cache, monkeypatch):
    monkeypatch.setenv("PYCONLYSE_TREATMENT_CACHE_LIMIT_BYTES", "not-a-byte-count")
    assert cache.get_cache_limit_bytes() == cache.DEFAULT_CACHE_LIMIT_BYTES
    assert cache.cache_size_bytes() == 0
    assert cache.is_within_cache("\0") is False


def test_cache_rejects_missing_source_without_creating_cache(cache, tmp_path):
    with pytest.raises(ValueError, match="Source file does not exist"):
        cache.cache_file(str(tmp_path / "missing.h5"))

    assert not cache.get_cache_root().exists()


def test_cache_pruning_skips_disappeared_protected_and_locked_entries(
    cache, monkeypatch, tmp_path
):
    kept = tmp_path / "keep.h5"
    locked = tmp_path / "locked.h5"
    removable = tmp_path / "remove.h5"
    for path in (kept, locked, removable):
        path.write_bytes(b"fixture")
    disappeared = SimpleNamespace(stat=Mock(side_effect=FileNotFoundError("vanished")))
    locked_entry = SimpleNamespace(
        stat=locked.stat, resolve=locked.resolve, unlink=Mock(side_effect=PermissionError("locked"))
    )
    monkeypatch.setattr(cache, "_iter_cache_files", lambda _root: [
        disappeared, kept, locked_entry, removable
    ])

    assert cache.cache_size_bytes(tmp_path) == 21
    pruned = cache.prune_cache(tmp_path, limit_bytes=0, keep_paths=[kept])

    assert pruned["size_bytes"] == 14
    assert pruned["removed"] == [str(removable)]
    assert kept.exists()
    assert locked.exists()
    assert not removable.exists()
    assert disappeared.stat.call_count == 2
    locked_entry.unlink.assert_called_once_with()


def test_cache_recopies_source_when_cached_metadata_read_fails(cache, monkeypatch, tmp_path):
    source = tmp_path / "measurement.h5"
    source.write_bytes(b"stale")
    os.utime(source, (1500000000, 1500000000))
    target = Path(cache.cache_file(str(source))["cached_path"])
    source.write_bytes(b"fresh")
    os.utime(source, (1500000000, 1500000000))

    original_stat = Path.stat
    target_checks = 0

    def flaky_stat(path, *args, **kwargs):
        nonlocal target_checks
        if path == target:
            target_checks += 1
            if target_checks == 2:
                raise OSError("could not stat cached file")
        return original_stat(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", flaky_stat)
        refreshed = cache.cache_file(str(source))

    assert target_checks >= 2
    assert refreshed["cached_path"] == str(target)
    assert target.read_bytes() == b"fresh"
    assert not target.with_suffix(".h5.tmp").exists()


@pytest.mark.parametrize(
    ("operation", "comments", "error"),
    [
        ("get_file_info", "malformed image", "Could not read first map from file"),
        ("get_preview", "malformed image", "malformed image"),
        ("get_preview", "", "Could not preview file"),
    ],
)
def test_file_info_and_preview_report_unreadable_measurement(
    service, tmp_path, monkeypatch, operation, comments, error
):
    path = tmp_path / "capture.h5"
    opener = SimpleNamespace(read_map=Mock(return_value=(False, comments)))
    monkeypatch.setattr(service, "_get_opener_and_info", Mock(return_value=(opener, None)))

    with pytest.raises(ValueError, match=error):
        getattr(service, operation)(path)

    opener.read_map.assert_called_once_with(path, 0)


def test_treatment_rejects_unsupported_experiment_and_unassigned_file(service, tmp_path):
    with pytest.raises(ValueError, match="Unsupported experiment type"):
        service.calc_abs("session", {"exp_type": "unknown"})

    with pytest.raises(ValueError, match="File for 'NOISE' is not assigned"):
        service.average_noise("session", {"paths": {}})

    with pytest.raises(ValueError, match="Assigned file for 'NOISE' does not exist"):
        service.average_noise("session", {"paths": {"NOISE": tmp_path / "absent.h5"}})

    assert service.get_skana_result("session") is None


def test_treatment_distinguishes_unsupported_extension_from_unavailable_opener(
    service, tmp_path
):
    with pytest.raises(ValueError, match="Unsupported file type '.unknown'"):
        service.get_file_info(tmp_path / "capture.unknown")

    service._openers.clear()
    with pytest.raises(ValueError, match="Support for '.h5' files is not available"):
        service.get_file_info(tmp_path / "capture.h5")


def test_saving_requires_calculated_result_and_explicit_destination(service, tmp_path):
    with pytest.raises(ValueError, match="No calculated result is available to save"):
        service.save_result("session", {"save_folder": tmp_path, "save_file_name": "od.dat"})

    service._runtimes["session"] = {
        **service._empty_runtime(),
        "result": np.array([[0.2]]),
        "result_info": _axes(),
    }
    with pytest.raises(ValueError, match="save_folder is not configured"):
        service.save_result("session", {"save_file_name": "od.dat"})

    with pytest.raises(ValueError, match="save_file_name is not configured"):
        service.save_result("session", {"save_folder": tmp_path})

    assert list(tmp_path.iterdir()) == []


def test_skana_refuses_oversized_full_resolution_result(service):
    data = np.broadcast_to(0.125, (2001, 1000))
    service._runtimes["session"] = {
        **service._empty_runtime(),
        "result": data,
        "result_info": _axes(),
    }

    with pytest.raises(ValueError, match="OD exceeds 2 million cells"):
        service.get_skana_result("session")

    assert service._runtimes["session"]["result"] is data


def _axes():
    return SimpleNamespace(
        number_maps=2,
        wavelengths_length=2,
        timedelays_length=3,
        wavelengths=np.array([500.0, 550.0]),
        timedelays=np.array([0.0, 0.5, 1.0]),
        scaling_yunit="us",
    )


def _write_h5(path, frames, wavelengths=(500.0, 550.0), included=None):
    import h5py

    frames = np.asarray(frames)
    with h5py.File(path, "w") as data:
        data["raw_data"] = frames
        data["wavelengths"] = wavelengths
        data["timedelays"] = [0.0, 0.5, 1.0]
        data.create_group("metadata")
        if included is not None:
            data.create_group("map_selection")["included"] = included
    return path


@pytest.fixture
def paired_h5(tmp_path):
    # Legacy H5 keeps roles in alternating map order. The first map is BASE.
    base = np.array([[15, 15, 21], [25, 25, 41]])
    absorption = np.array([[15, 15, 11], [25, 25, 21]])
    noise = np.ones_like(base)
    discarded_pair = np.full_like(base, 100)
    data = _write_h5(
        tmp_path / "alternating.h5",
        [base, absorption, discarded_pair, discarded_pair],
        included=[True, True, False, False],
    )
    dark = _write_h5(tmp_path / "dark.h5", [noise])
    return {"ABS+BASE": data, "NOISE": dark}


@pytest.mark.parametrize("mode", ["averaged", "matched_spectral_sum"])
def test_legacy_h5_reduces_selected_alternating_maps_and_uses_bruit(
    service, paired_h5, mode
):
    state = {
        "exp_type": "HIS+NOISE",
        "paths": paired_h5,
        "calc_mode": mode,
        "first_map_with_electrons": False,
        "spectral_reference": {"source": str(paired_h5["ABS+BASE"]), "start": 0, "stop": 2},
    }

    preview = service.calc_abs("session", state)

    assert preview["result_ready"] is True
    assert preview["shape"] == [2, 3]
    np.testing.assert_allclose(service.get_skana_result("session").data, [
        [0.0, 0.0, np.log10(2)],
        [0.0, 0.0, np.log10(2)],
    ])


def test_paired_treatment_rejects_mismatched_bruit_axes(service, paired_h5, tmp_path):
    wrong = _write_h5(
        tmp_path / "wrong-axes.h5", [np.ones((2, 3))], wavelengths=(500.0, 575.0)
    )

    with pytest.raises(ValueError, match="BRUIT axes do not match the paired data"):
        service.calc_abs("session", {
            "exp_type": "HIS+NOISE",
            "paths": {**paired_h5, "NOISE": wrong},
            "calc_mode": "averaged",
        })

    assert service.get_skana_result("session") is None


def test_paired_treatment_rejects_bruit_without_selected_frames(service, paired_h5, tmp_path):
    excluded = _write_h5(
        tmp_path / "excluded.h5", [np.ones((2, 3))], included=[False]
    )

    with pytest.raises(ValueError, match="No active frames in the selected phase"):
        service.calc_abs("session", {
            "exp_type": "HIS+NOISE",
            "paths": {**paired_h5, "NOISE": excluded},
            "calc_mode": "averaged",
        })

    assert service.get_skana_result("session") is None


@pytest.mark.parametrize(
    ("mode", "base_wavelengths", "error"),
    [
        ("matched_spectral_sum", (500.0, 570.0), "ABS, BASE and BRUIT axes do not match"),
        ("averaged", (500.0,), "ABS, BASE and NOISE shapes do not match"),
    ],
)
def test_treatment_rejects_incompatible_separate_phase_files(
    service, tmp_path, mode, base_wavelengths, error
):
    paths = {
        "ABS": _write_h5(tmp_path / "abs.h5", [np.ones((2, 3))]),
        "BASE": _write_h5(
            tmp_path / "base.h5", [np.ones((len(base_wavelengths), 3))],
            wavelengths=base_wavelengths,
        ),
        "NOISE": _write_h5(tmp_path / "dark.h5", [np.ones((2, 3))]),
    }
    with pytest.raises(ValueError, match=error):
        service.calc_abs("session", {
            "exp_type": "ABS+BASE+NOISE",
            "paths": paths,
            "calc_mode": mode,
            "spectral_reference": {"source": str(paths["ABS"]), "start": 0, "stop": 2},
        })

    assert service.get_skana_result("session") is None


@pytest.fixture
def legacy_his(service, tmp_path, monkeypatch):
    capture = tmp_path / "capture.his"
    noise = tmp_path / "dark.his"
    capture.touch()
    noise.touch()
    absorption = SimpleNamespace(data=np.full((2, 3), 5.0))
    baseline = SimpleNamespace(data=np.full((2, 3), 9.0))
    opener = SimpleNamespace(
        give_pair_maps=Mock(return_value=[(absorption, baseline)]),
        average_map=Mock(return_value=np.full((2, 3), 1.0)),
    )
    monkeypatch.setattr(service, "_get_opener_and_info", Mock(return_value=(opener, _axes())))
    return opener, {"ABS+BASE": capture, "NOISE": noise}


def test_legacy_his_uses_precomputed_noise_without_reopening_noise_maps(service, legacy_his):
    opener, paths = legacy_his
    service.average_noise("session", {"paths": paths})

    service.calc_abs("session", {"exp_type": "HIS+NOISE", "calc_mode": "individual", "paths": paths})

    opener.average_map.assert_called_once_with(paths["NOISE"])
    opener.give_pair_maps.assert_called_once_with(paths["ABS+BASE"])
    np.testing.assert_allclose(service.get_skana_result("session").data, np.log10(2))


def test_treatment_reports_opener_without_pair_support(service, legacy_his):
    opener, paths = legacy_his
    del opener.give_pair_maps

    with pytest.raises(ValueError, match="Selected file type does not support paired HIS maps"):
        service.calc_abs("session", {"exp_type": "HIS+NOISE", "paths": paths})

    opener.average_map.assert_not_called()


def test_legacy_his_reports_no_pairs_before_calculating_od(service, legacy_his):
    opener, paths = legacy_his
    opener.give_pair_maps.return_value = []

    with pytest.raises(ValueError, match="No paired maps were found"):
        service.calc_abs("session", {"exp_type": "HIS+NOISE", "paths": paths})

    assert service.get_skana_result("session") is None


def test_legacy_his_checks_noise_shape_before_correcting_pairs(service, legacy_his):
    opener, paths = legacy_his
    opener.average_map.return_value = np.ones((3, 2))

    with pytest.raises(ValueError, match="Averaged NOISE shape does not match HIS map shape"):
        service.calc_abs("session", {"exp_type": "HIS+NOISE", "paths": paths})

    assert service.get_skana_result("session") is None


def test_legacy_his_rejects_unknown_calculation_mode(service, legacy_his):
    _, paths = legacy_his

    with pytest.raises(ValueError, match="Unsupported calculation mode 'unknown'"):
        service.calc_abs("session", {
            "exp_type": "HIS+NOISE", "calc_mode": "unknown", "paths": paths,
        })

    assert service.get_skana_result("session") is None


def test_preview_downsampling_keeps_axis_endpoints_and_nonmatrix_input(service):
    axis = np.arange(129)
    np.testing.assert_array_equal(service._downsample_1d(axis, limit=3), [0, 64, 128])
    np.testing.assert_array_equal(service._downsample_2d(axis, limit=3), axis)
