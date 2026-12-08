"""Exercise live acquisition and independent archive analysis with the Qt emulator."""

import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

import h5py
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QDialog, QDialogButtonBox, QMessageBox, QSpinBox, QTabWidget

import avantes_dual_viewer as viewer_module
from avantes_analysis import fit_mcr
from avantes_data_window import ArchiveWindow
from avantes_live_mcr import align_components, fit_live_snapshot, read_live_snapshot
from avantes_mcr_residuals import ReconstructionErrorPlots
from avantes_od_map import ODHeatmapWindow
from avantes_run import AvantesRun
from avantes_run_view import read_od_view


def make_archive(path):
    """Create a Fricke-like UV band with a known rate and a measured reference drift."""
    nm = np.r_[np.arange(280., 361., 4.), 790., 800., 810.]
    spectrum = np.exp(-((nm - 304) / 23) ** 2)
    drift = np.exp(-((nm - 330) / 21) ** 2) * 0.08
    counts = np.full(nm.shape, 1000.)
    epoch = 1000.
    archive = AvantesRun.create(path, (nm, nm), ("sample", "monitor"), epoch, {
        "sample_name": "Demo Fricke",
        "exposure": dict(sample_volume_ml=2., window_diameter_mm=8., path_length_mm=10.,
                         cell_type="QZ", irradiating_at_start=True),
    }, {})
    archive.add_blank(0, [dict(ch1=counts, ch2=counts, metadata={"utc_s": epoch})],
                      np.zeros_like(nm), initial=True)
    for elapsed in np.arange(0., 120., 10.):
        od = (0.03 + 0.04 * elapsed / 60) * spectrum + drift * elapsed / 120
        archive.append(elapsed, epoch + elapsed, counts, counts, od, od, {})
    archive.mark_irradiation(False, epoch + 120)
    archive.add_blank(120, [dict(ch1=counts, ch2=counts, metadata={"utc_s": epoch + 120})], drift)
    return archive


class LiveSnapshotTests(unittest.TestCase):
    def test_measured_reference_drift_and_unmeasured_tail(self):
        with TemporaryDirectory() as folder:
            run = make_archive(Path(folder) / "archive.h5")
            with h5py.File(run.path, "r") as file:
                tail = file["entry/od_live/od"][11]
            run.append(150, 1150, None, None, tail, tail, {})
            before = run.path.read_bytes()
            snap = read_live_snapshot(run)
            grid = snap.wavelength
            band = np.exp(-((grid - 304) / 23) ** 2)
            np.testing.assert_allclose(snap.od[10], (0.03 + 0.04 * 100 / 60) * band)
            self.assertEqual(snap.time[-1], 150)
            self.assertEqual(snap.latest_reference, 120)
            self.assertEqual(snap.reference_count, 2)
            np.testing.assert_allclose(snap.od[-1], tail - 0.08 * np.exp(-((grid - 330) / 21) ** 2))
            fit = fit_live_snapshot(snap, 1)
            self.assertEqual(fit["time"][-1], 150)
            self.assertEqual(run.path.read_bytes(), before)
            with self.assertRaisesRegex(ValueError, "Waiting"):
                fit_live_snapshot(snap, len(snap.time))

    def test_component_color_order_survives_permutation_and_sign_change(self):
        old = dict(wavelength=np.arange(3), spectra=np.array([[1, 0, 0], [0, 1, 0]]))
        new = dict(wavelength=np.arange(3), spectra=np.array([[0, -1, 0], [1, 0, 0]]),
                   amplitudes=np.array([[-2, 3]]))
        aligned = align_components(old, new, signed=True)
        np.testing.assert_array_equal(aligned["spectra"], old["spectra"])
        np.testing.assert_array_equal(aligned["amplitudes"], [[3, 2]])
        self.assertIs(align_components(None, new), new)
        self.assertIs(align_components(dict(old, wavelength=np.arange(3) + 10), new), new)

    def test_archive_map_honors_committed_rows_and_legacy_blank(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "legacy.h5"
            with h5py.File(path, "w") as file:
                rows = file.create_group("measurements")
                rows.attrs["committed_rows"] = 2
                rows["time_s"] = [0, 1, 2]
                rows["od_raw"] = [[0.1, 0.2], [0.2, 0.4], [99, 99]]
                file["wavelength_nm/ch1"] = [300, 310]
                blank = file.create_group("blanks/00000000")
                blank.attrs["initial"] = True
                blank["od_raw"] = [0.05, 0.1]
                wavelength, od, elapsed = read_od_view(file, 1, "od_vs_blank", (0, 2), 1)
                np.testing.assert_allclose(wavelength, [300, 310])
                np.testing.assert_allclose(elapsed, [1])
                np.testing.assert_allclose(od, [[0.15, 0.3]])
                with self.assertRaisesRegex(ValueError, "Unknown OD dataset"):
                    read_od_view(file, 1, "unsupported", None, 500)

            run = make_archive(Path(folder) / "archive.h5")
            self.assertTrue(np.isnan(run.view("od_reprocessed")[1]).all())
            np.testing.assert_allclose(run.view("od_vs_blank")[1], run.view("od_raw")[1])
            _, correction, _ = run.view("blank_drift")
            self.assertGreater(float(correction[-1].max()), 0)


class ViewerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        cls.application.setQuitOnLastWindowClosed(False)

    def wait_for(self, condition, label, timeout=15):
        deadline = monotonic() + timeout
        while not condition() and monotonic() < deadline:
            QTest.qWait(25)
        self.assertTrue(condition(), label)

    def test_archive_and_live_fit_during_timed_collection(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            archive = make_archive(folder / "old.h5")
            before = archive.path.read_bytes()
            with patch.dict(os.environ, AVANTES_EMULATOR="1", AVANTES_DEMO_KINETICS="1",
                            AVANTES_DEMO_DURATION_S="14", AVANTES_RECOVERY_DIRECTORY=str(folder / "recovery")):
                with patch.object(viewer_module, "DEFAULT_SETTINGS_JSON", folder / "settings.json"), patch.object(
                    viewer_module.AvantesDualViewer, "setup_logging",
                    lambda window: setattr(window, "logger", logging.getLogger("gamma-test")),
                ), patch.object(QMessageBox, "warning", side_effect=AssertionError("Unexpected warning")), patch.object(
                    QMessageBox, "critical", side_effect=AssertionError("Unexpected critical error"),
                ):
                    self.exercise_viewer(folder, archive)
            self.assertEqual(archive.path.read_bytes(), before)

    def exercise_viewer(self, folder, archive):
        window = viewer_module.AvantesDualViewer()
        try:
            window.show()
            self.wait_for(lambda: window.spec1_widget.spec and window.spec2_widget.spec, "Emulators connected")
            window.show_live_mcr()
            self.assertIsNone(window.live_mcr_window)
            with patch("avantes_data_window.QFileDialog.getOpenFileName", return_value=("", "")):
                window.open_archive()
            self.assertFalse(window.findChildren(ArchiveWindow))
            window.save_folder_input.setText(str(folder))
            window.save_name_input.setText("live")
            window.measured_volume_spin.setValue(2)
            window.aperture_diameter_spin.setValue(8)
            window.cell_type_combo.setCurrentIndex(1)
            window.auto_lamp_management_enabled = False
            window.lamp_off_between_points_enabled = False
            window.ref_repeats_spin.setValue(1)
            window.ref_blocks_spin.setValue(1)
            window.collection_rate_spin.setValue(1)
            self.assertEqual(window.get_detector_average_count(), 40)
            self.assertEqual(window.spec1_widget.integration_spin.value(), 1)
            self.assertEqual(window.arduino_frequency_hz, 40)
            for button, role in ((window.measure_bg_btn, "background"), (window.measure_empty_btn, "empty"),
                                 (window.measure_ref_btn, "reference")):
                button.click()
                self.wait_for(lambda: role in window.calibration_blocks and window.calibration_capture is None
                              and window.current_measurement_role is None, role)
            window.start_collection_btn.click()
            self.assertTrue(window.data_collection_active, window.statusBar().currentMessage())
            self.wait_for(lambda: window.collection_point_index >= 3, "Timed spectra were written")
            run = window.collection_run
            self.assertFalse(window.resume_hdf5_action.isEnabled())

            window.show_od_map_btn.click()
            heatmap = window.od_heatmap_window
            map_height, profiles_height = heatmap.vertical_splitter.sizes()
            self.assertGreater(profiles_height, map_height)
            heatmap.wavelength_region.setRegion([300, 430])
            heatmap.time_region.setRegion([0.5, 2])
            heatmap.vertical_splitter.setSizes([170, 370])
            heatmap.stop_following()
            heatmap.plot.setXRange(290, 490, padding=0)
            heatmap.plot.setYRange(0.1, 2.1, padding=0)
            layout = heatmap.vertical_splitter.sizes()
            limits = heatmap.plot.viewRange()
            heatmap.close()
            self.assertEqual(window.show_od_map_btn.text(), "Show DC")
            window.show_od_map_btn.click()
            self.assertIs(window.od_heatmap_window, heatmap)
            self.assertEqual(heatmap.wavelength_region.getRegion(), (300, 430))
            self.assertEqual(heatmap.time_region.getRegion(), (0.5, 2))
            self.assertEqual(heatmap.vertical_splitter.sizes(), layout)
            np.testing.assert_allclose(heatmap.plot.viewRange(), limits)
            heatmap.load_detail()
            self.assertEqual(heatmap.detail_range, tuple(limits[1]))
            heatmap.show_overview()
            self.assertIsNone(heatmap.detail_range)
            self.assertTrue(heatmap.follow_data)
            heatmap.od_source.setCurrentIndex(heatmap.od_source.findData("od_reprocessed"))
            self.assertFalse(heatmap.image_item.isVisible())
            heatmap.od_source.setCurrentIndex(heatmap.od_source.findData("od_delta"))
            self.assertTrue(heatmap.image_item.isVisible())

            window.show_mcr_btn.click()
            live = window.live_mcr_window
            self.wait_for(lambda: live.result is not None, "Live MCR result")
            initial_time = live.result["time"][-1]
            self.assertIn("No repeated reference", live.summary.text())
            before_archive = run.info()[-1]
            with patch("avantes_data_window.QFileDialog.getOpenFileName", return_value=(str(archive.path), "")):
                data_menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "Data")
                next(action for action in data_menu.actions() if action.text().startswith("Open HDF5 for Analysis")).trigger()
            old = window.findChild(ArchiveWindow)
            self.assertIsNotNone(old)
            self.assertIs(window.collection_run, run)
            self.assertEqual(old.total_rows, 12)
            self.assertTrue(window.data_collection_active)
            measured = old.heatmap.copy()
            old.od_source.setCurrentIndex(old.od_source.findData("od_corrected"))
            self.assertTrue(old.image_item.isVisible())
            self.assertFalse(np.allclose(old.heatmap, measured, equal_nan=True))
            old.od_source.setCurrentIndex(old.od_source.findData("blank_drift"))
            self.assertTrue(old.image_item.isVisible())
            old.od_source.setCurrentIndex(old.od_source.findData("od_corrected"))
            old.wavelength_region.setRegion((288, 312))
            old.time_region.setRegion((20, 40))
            self.assertEqual(old.kinetics_curve.getData()[0].size, old.total_rows)
            self.assertEqual(old.spectrum_curve.getData()[0].size, len(old.wavelengths))
            extra = old.add_profile_region(0, (320, 344))
            self.assertFalse(np.allclose(old.kinetics_curve.getData()[1],
                                         old.profile_curves[extra].getData()[1], equal_nan=True))
            with patch("avantes_data_window.QFileDialog.getOpenFileName", return_value=(str(archive.path), "")):
                window.open_archive()
            self.assertEqual(window.findChildren(ArchiveWindow), [old])
            with patch("avantes_data_window.QFileDialog.getOpenFileName", return_value=(str(run.path), "")), patch(
                "avantes_data_window.QMessageBox.warning"
            ) as warning:
                window.open_archive()
                self.assertIn("attached to acquisition", warning.call_args.args[-1])
            with patch("avantes_data_window.QFileDialog.getOpenFileName",
                       return_value=(str(folder / "missing.h5"), "")), patch(
                "avantes_data_window.QMessageBox.warning"
            ) as warning:
                window.open_archive()
                warning.assert_called_once()
            with self.assertRaisesRegex(ValueError, "Close this file"):
                window.load_collection_hdf5_file(archive.path)
            old.show_saved_mcr()
            self.assertIn("No MCR-ALS fit", old.statusBar().currentMessage())

            old.mcr_action.trigger()
            options = old.findChild(QDialog)
            options.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()
            self.assertTrue(old.mcr_action.isEnabled())
            QTest.qWait(25)
            old.mcr_action.trigger()
            options = old.findChild(QDialog)
            options.findChild(QSpinBox).setValue(2)
            options.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
            self.wait_for(lambda: old.worker is None and old.statusBar().currentMessage() == "Archive fit complete.",
                          "Archive MCR completes")
            archived_fit = old.findChild(QDialog)
            self.assertFalse(archived_fit.isModal())
            archived_fit.findChild(QTabWidget).setCurrentIndex(1)
            archived_fit.findChild(QCheckBox).click()
            errors = archived_fit.findChild(ReconstructionErrorPlots)
            self.assertTrue(errors.isVisible())
            self.assertTrue(np.isfinite(errors.time_curve.getData()[1]).all())
            self.wait_for(lambda: window.collection_point_index >= before_archive + 3,
                          "Acquisition continues with the corrected archive and two-component fit open")

            old.show_fricke()
            fricke = old.fricke_dialog
            old.show_fricke()
            self.assertIs(old.fricke_dialog, fricke)
            self.assertFalse(fricke.isModal())
            self.assertEqual(fricke.volume.value(), 2)
            fricke.calculate_button.click()
            self.wait_for(lambda: fricke.status.text() == "Calculation complete.", "Archive Fricke calculation")
            self.assertFalse(fricke.findChild(QDialog).isModal())
            self.wait_for(lambda: live.result["time"][-1] > initial_time, "Live fit refreshed during archive analysis")
            self.assertTrue(window.data_collection_active)
            self.assertIs(window.collection_run, run)
            with h5py.File(run.path, "r") as file:
                count = int(file["entry/acquisition"].attrs["committed_rows"])
                self.assertGreaterEqual(count, before_archive + 3)
                elapsed = file["entry/acquisition/time"][:count]
                self.assertTrue(np.all(np.diff(elapsed) > 0))
                self.assertLess(float(np.median(np.diff(elapsed))), 1.25)
                self.assertLess(float(np.max(np.diff(elapsed))), 1.75)
                self.assertEqual(len(file["entry/processing"]), 0)
                np.testing.assert_array_equal(file["entry/instrument/detector_1/averages_set"][:count], 40)

            settings = window.spectrometer_settings_window
            start_geometry = window.plot_od.geometry()
            settings_menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "Settings")
            next(action for action in settings_menu.actions() if action.text() == "Spectrometer Settings…").trigger()
            self.assertTrue(settings.isVisible())
            self.assertFalse(settings.isModal())
            self.assertEqual(window.plot_od.geometry(), start_geometry)
            self.assertTrue(window.spec1_widget.averages_spin.isReadOnly())
            self.wait_for(lambda: window.current_measurement_role == "collection", "Readout in flight")
            in_flight = window.collection_point_index
            window.spec1_widget.averages_spin.setValue(49)
            self.assertEqual(window.spec1_widget.averages_spin.value(), 40)
            self.assertEqual(window.spec2_widget.averages_spin.value(), 40)
            self.wait_for(lambda: window.collection_point_index >= in_flight + 2, "Fixed averages recorded")
            self.assertEqual(window.collection_rate_spin.value(), 1.00)
            settings.close()
            with h5py.File(run.path, "r") as file:
                for detector in ("detector_1", "detector_2"):
                    definition = file[f"entry/instrument/{detector}"]
                    np.testing.assert_array_equal(definition["averages_set"][in_flight:in_flight + 2], [40, 40])
                    np.testing.assert_allclose(definition["count_time_set"][in_flight:in_flight + 2], 0.001)

            fricke.reject()
            self.assertIsNone(old.fricke_dialog)
            old.close()
            live.settings.click()
            live_settings = live.findChild(QDialog)
            live_settings.findChild(QSpinBox).setValue(2)
            live_settings.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
            self.assertTrue(live.settings.isEnabled())
            self.wait_for(lambda: live.result is not None, "Live fit after settings changed")
            self.assertEqual(len(live.result["spectra"]), 2)
            window.start_collection_btn.click()
            self.assertFalse(window.data_collection_active)
            self.wait_for(lambda: window.current_measurement_role is None, "Last sample read finished")
            window.add_blank_btn.click()
            self.wait_for(lambda: window.current_measurement_role is None and window.calibration_capture is None,
                          "Final reference complete")
            self.wait_for(lambda: "Corrected using measured references" in live.summary.text(),
                          "New reference refits the live matrix")
            window.new_named_run()
            live.refresh()
            self.assertIn("no longer attached", live.summary.text())
            live.close()
            self.assertFalse(live.timer.isActive())
        finally:
            for live in (window.live_mcr_window,):
                if live is not None and live.worker is not None:
                    self.wait_for(lambda: live.worker is None, "Live worker ends")
            window.close()
            QTest.qWait(50)

    def test_rejected_archive_actions_and_saved_fit(self):
        with TemporaryDirectory() as directory:
            run = make_archive(Path(directory) / "archive.h5")
            fit_mcr(run, 1)
            old = ArchiveWindow(None, run)
            old.show()
            try:
                old.show_saved_mcr()
                self.assertEqual(old.findChild(QDialog).windowTitle(), "MCR-ALS")
                old.mcr_action.setEnabled(False)
                old.start_fit({"components": 0})
                old.run_mcr()
                self.assertFalse(old.close())
                self.wait_for(lambda: old.worker is None, "Failed worker ended")
                self.assertIn("Components and iteration limit must be positive", old.statusBar().currentMessage())
                self.assertTrue(old.mcr_action.isEnabled())
                with patch("avantes_data_window.FrickeDoseRateDialog.load_file", side_effect=ValueError("No references")), patch(
                    "avantes_data_window.QMessageBox.warning"
                ) as warning:
                    old.show_fricke()
                    warning.assert_called_once()
                self.assertIsNone(old.fricke_dialog)
                run.path.unlink()
                old.render()
                self.assertTrue(old.statusBar().currentMessage())
                old.show_saved_mcr()
                self.assertTrue(old.statusBar().currentMessage())
            finally:
                old.close()

    def test_archive_without_sample_data_is_rejected(self):
        with TemporaryDirectory() as directory:
            grid = np.array([300., 310.])
            run = AvantesRun.create(Path(directory) / "empty.h5", (grid, grid), ["first", "second"], 0, {}, {})
            with self.assertRaisesRegex(ValueError, "no recorded sample spectra"):
                ArchiveWindow(None, run)

    def test_empty_and_invalid_map_do_not_leave_stale_profiles(self):
        window = ODHeatmapWindow()
        wavelength = np.array([300., 310.])
        try:
            window.set_heatmap(wavelength, [[0.1, 0.2]], [0.0], 1)
            window.time_region.setRegion((3., 4.))
            window.wavelength_region.setRegion((400., 500.))
            self.assertIsNone(window.spectrum_curve.getData()[0])
            self.assertIsNone(window.kinetics_curve.getData()[0])
            window.set_heatmap(wavelength, [[np.nan, np.nan]], [1.0], 2)
            self.assertFalse(window.image_item.isVisible())
            window.wavelength_region.setRegion((295., 315.))
            self.assertIsNone(window.kinetics_curve.getData()[0])
            window.set_heatmap(wavelength, [], [], 2)
            self.assertIsNone(window.heatmap)
            self.assertIn("no points in range", window.plot.getPlotItem().titleLabel.text)
        finally:
            window.close()
