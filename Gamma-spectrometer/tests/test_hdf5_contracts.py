"""Check legacy migration, calibrated data integrity and invalid HDF5 input."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import h5py
import numpy as np

from avantes_analysis import fit_mcr, main, validate_schema
from avantes_fricke import read_fricke_run, recorded_intervals
from avantes_h5 import TEXT, missing_sample_fields, missing_reference_fields, probe_volume_ml
from avantes_run import AvantesRun, _new_run_file, _open_run_for_write
from test_live_archive import make_archive


def legacy_file(path):
    """Create a v1 run with known detector counts and two reference anchors."""
    settings = {"version": 1}
    metadata = {"utc_s": 100, "channels": [{"averages": 40}, {"averages": 40}]}
    with h5py.File(path, "w") as file:
        file.attrs.update(format="avantes-gamma", version=1, started_utc_s=100.,
                          serials_json=json.dumps(["one", "two"]), settings_json=json.dumps(settings))
        file["wavelength_nm/ch1"] = file["wavelength_nm/ch2"] = [300., 310., 320.]
        rows = file.create_group("measurements")
        rows.attrs["committed_rows"] = 3
        rows["time_s"] = [0., 1., 2.]
        rows["utc_s"] = [100., 101., 102.]
        rows["ch1_counts"] = rows["ch2_counts"] = [[101, 102, 103], [105, 106, 107], [108, 109, 110]]
        rows["od_raw"] = rows["od_delta"] = np.arange(9).reshape(3, 3) * 0.02
        rows.create_dataset("metadata_json", data=[json.dumps(metadata)] * 3, dtype=TEXT)
        file.create_dataset("events_json", data=['{"event":"start","utc_s":100}'], dtype=TEXT)
        for path_name, counts in (("calibration/background", 1), ("calibration/reference", 100),
                                  ("blanks/00000000", 100), ("blanks/00000001", 90)):
            group = file.create_group(path_name)
            group["ch1_counts"] = group["ch2_counts"] = [[counts] * 3]
            group.create_dataset("metadata_json", data=[json.dumps(metadata)], dtype=TEXT)
            if path_name.startswith("blanks"):
                initial = path_name.endswith("0")
                group.attrs.update(time_s=0 if initial else 3, initial=initial)
                group["od_raw"] = [0 if initial else 0.01] * 3
    return AvantesRun(path)


class FileContracts(unittest.TestCase):
    def test_upgrade_preserves_legacy_counts_and_original(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            legacy = legacy_file(folder / "original.h5")
            before = legacy.path.read_bytes()
            target = folder / "upgraded.h5"
            with patch("sys.argv", ["analysis", "upgrade", str(legacy.path), str(target)]), redirect_stdout(StringIO()):
                main()
            upgraded = AvantesRun(target)
            self.assertEqual(validate_schema(upgraded), 3)
            with h5py.File(target, "r") as file:
                np.testing.assert_array_equal(file["entry/raw_ch1/data"][-1], [108, 109, 110])
                np.testing.assert_array_equal(file["entry/instrument/detector_2/averages_set"][:], [40] * 3)
                self.assertEqual(len(file["entry/processing"]), 1)
            self.assertEqual(legacy.path.read_bytes(), before)
            self.assertEqual(legacy.latest_reference_utc(), 100)
            self.assertEqual(upgraded.preparation_info(), (False, ""))
            with self.assertRaisesRegex(ValueError, "Only version 1"):
                upgraded.upgrade(folder / "unused.h5")
            with self.assertRaisesRegex(ValueError, "version 1"):
                legacy.recalculate()

    def test_failed_creation_is_removed_and_busy_file_is_retried(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.h5"
            with self.assertRaisesRegex(RuntimeError, "injected"), _new_run_file(path):
                raise RuntimeError("injected")
            self.assertFalse(path.exists())
            archive = make_archive(path)
            import errno
            open_file = h5py.File
            busy = OSError(errno.EAGAIN, "locked")
            with patch("avantes_run.h5py.File", side_effect=[busy, open_file(path, "r+")]) as opened, patch(
                "avantes_run.time.sleep",
            ) as wait:
                with _open_run_for_write(archive.path) as container:
                    self.assertEqual(container.attrs["version"], 2)
                self.assertEqual(opened.call_count, 2)
                wait.assert_called_once_with(0.05)
            with patch("avantes_run.h5py.File", side_effect=PermissionError("unavailable")):
                with self.assertRaises(PermissionError):
                    _open_run_for_write(archive.path)

    def test_schema_corruption_and_invalid_fricke_input(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.h5"
            archive = make_archive(path)
            with self.assertRaisesRegex(ValueError, "not completed calibration"):
                archive.validate_continuation()
            with h5py.File(path, "r+") as file:
                file.attrs.modify("calibration_pending", False)
            with self.assertRaisesRegex(ValueError, "missing calibration"):
                archive.validate_continuation()
            first = archive.latest_reference_utc()
            archive.record_interruption(1200)
            self.assertEqual(archive.latest_reference_utc(), first)
            self.assertTrue(archive.dose_timeline_interrupted())
            self.assertTrue(np.isnan(archive.irradiation_seconds(-1)))
            with h5py.File(path, "r+") as file:
                entry = file["entry"]
                entry["acquisition"].attrs.modify("committed_rows", 13)
                with self.assertRaisesRegex(ValueError, "shorter"):
                    AvantesRun._resume_cutoff(entry)
                entry["acquisition"].attrs.modify("committed_rows", 12)
                entry["calibration"].attrs.modify("NX_class", "bad")
                entry["acquisition/time"][2] = entry["acquisition/time"][1]
            with self.assertRaisesRegex(ValueError, "strictly increasing"):
                read_fricke_run(path)
            with patch("sys.argv", ["analysis", "validate", str(path)]), redirect_stderr(StringIO()) as error:
                with self.assertRaises(SystemExit) as failure:
                    main()
                self.assertEqual(failure.exception.code, 1)
                self.assertIn("NXcollection", error.getvalue())

    def test_required_metadata_and_timing(self):
        self.assertEqual(len(missing_sample_fields({})), 4)
        self.assertEqual(len(missing_reference_fields({"reference_same_cell": False})), 2)
        self.assertAlmostEqual(probe_volume_ml({"window_diameter_mm": 8, "path_length_mm": 10}), 0.16 * np.pi)
        self.assertIn("No irradiation markers", recorded_intervals({}, 60)[1])
        with TemporaryDirectory() as directory:
            run = make_archive(Path(directory) / "test.h5")
            with h5py.File(run.path, "r+") as file:
                entry = file["entry"]
                state = entry["irradiation/state"]
                state["value"][:] = 0
                self.assertIn("No source-on time", recorded_intervals(entry, 121)[1])
                state["value"][:] = 1
                self.assertEqual(recorded_intervals(entry, 121)[0], ((0., 121.),))
                state["value"][0] = 5
                self.assertIn("markers are invalid", recorded_intervals(entry, 121)[1])

    def test_calibration_rejects_invalid_metadata_and_counts(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.h5"
            grid = np.array([300., 310., 320.])
            run = AvantesRun.create(path, (grid, grid), ["one", "two"], 0., {"sample_name": "pending"}, {})
            geometry = dict(sample_volume_ml=2, window_diameter_mm=8, path_length_mm=10, cell_type="QZ")
            with self.assertRaisesRegex(ValueError, "Complete sample metadata"):
                run.start_prepared_collection(1, {})
            with self.assertRaisesRegex(ValueError, "Measure Background"):
                run.start_prepared_collection(1, geometry)
            with self.assertRaisesRegex(ValueError, "At least two measured blanks"):
                run.recalculate()
            with self.assertRaisesRegex(ValueError, "at least two measured blanks"):
                fit_mcr(run, 1)
            with self.assertRaisesRegex(ValueError, "four committed"):
                read_fricke_run(path)
            for role in ("background", "empty", "reference"):
                capture = run.begin_capture(role, repeats=1, blocks_per_repeat=1)
                block = dict(ch1=np.ones_like(grid), ch2=np.ones_like(grid), metadata={"utc_s": 1.})
                run.append_capture_block(capture, block)
                run.finish_capture(capture)
            with self.assertRaisesRegex(ValueError, "no valid OD"):
                run.start_prepared_collection(2, geometry)
            with self.assertRaisesRegex(ValueError, "Choose Empty or Reference"):
                run.reprocess_raw(zero="background")
            with self.assertRaisesRegex(ValueError, "Invalid calibration capture ID"):
                run.preview_calibration("reference", {"reference": "background"}, "reference")
            with self.assertRaisesRegex(ValueError, "not a completed reference"):
                run.preview_calibration("reference", {"reference": "00000000"}, "reference")
            with self.assertRaisesRegex(ValueError, "Unknown calibration role"):
                run.preview_calibration("blank", {}, "reference")

    def test_fricke_invalid_ref_and_wavelength_axes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fricke.h5"
            make_archive(path)
            with h5py.File(path, "r+") as file:
                file.attrs.modify("version", 1)
            with self.assertRaisesRegex(ValueError, "HDF5 v2"):
                read_fricke_run(path)
            with h5py.File(path, "r+") as file:
                file.attrs.modify("version", 2)
                file["entry/od_live/wavelength"][0] = 800
            with self.assertRaisesRegex(ValueError, "wavelength axis"):
                read_fricke_run(path)
            with h5py.File(path, "r+") as file:
                file["entry/od_live/wavelength"][0] = 280
                file["entry/blanks/00000001/anchor_time"][()] = 0
            with self.assertRaisesRegex(ValueError, "reference spectra or timestamps"):
                read_fricke_run(path)
            with h5py.File(path, "r+") as file:
                del file["entry/blanks/00000001"]
            with self.assertRaisesRegex(ValueError, "at least one Add Reference"):
                read_fricke_run(path)

    def test_reference_publication_rolls_back_failed_anchor_and_keeps_provenance(self):
        with TemporaryDirectory() as directory:
            run = make_archive(Path(directory) / "references.h5")
            grid, od, _ = run.view()
            with self.assertRaisesRegex(ValueError, "follow the previous anchor"):
                run.add_blank(60, [], od[-1])
            with self.assertRaises(KeyError):
                run.add_blank(130, [dict(ch1=np.ones_like(grid), ch2=np.ones_like(grid), metadata={})], od[-1])
            with h5py.File(run.path, "r") as file:
                self.assertEqual(len(file["entry/blanks"]), 2)
            schedule = dict(delay_minutes=1, requested_utc_s=1070, due_utc_s=1130, auto_capture=True)
            run.add_blank(130, [dict(ch1=np.ones_like(grid), ch2=np.ones_like(grid),
                                     metadata=dict(utc_s=1130, blank_schedule=schedule))], od[-1])
            with h5py.File(run.path, "r") as file:
                group = file["entry/blanks/00000002"]
                self.assertEqual(group["requested_delay"][()], 60)
                self.assertTrue(group["automatic_capture"][()])
            with self.assertRaisesRegex(ValueError, "timestamps"):
                run.append(-1, 900, None, None, None, None, {})
            with self.assertRaisesRegex(ValueError, "chronological"):
                run.mark_irradiation(True, 900)

    def test_validation_detects_broken_lengths_axes_and_processing_provenance(self):
        with TemporaryDirectory() as directory:
            run = make_archive(Path(directory) / "invalid.h5")
            with h5py.File(run.path, "r+") as file:
                counts = file["entry/raw_ch1/data"]
                counts.resize(13, axis=0)
            with self.assertRaisesRegex(ValueError, "13 rows, expected 12"):
                validate_schema(run)
            with h5py.File(run.path, "r+") as file:
                file["entry/raw_ch1/data"].resize(12, axis=0)
                process = next(iter(file["entry/processing"].values()))
                process["parameters/source"][()] = "/missing"
            with self.assertRaisesRegex(ValueError, "Invalid processing provenance"):
                validate_schema(run)
            with h5py.File(run.path, "r+") as file:
                process = next(iter(file["entry/processing"].values()))
                process["parameters/source"][()] = "/entry/od_live/delta_od"
                file["entry/od_live"].attrs.modify("signal", "wavelength")
            with self.assertRaisesRegex(ValueError, "Signal and axes differ"):
                validate_schema(run)
