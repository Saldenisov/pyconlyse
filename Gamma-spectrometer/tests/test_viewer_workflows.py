"""Exercise settings, analysis, export and resume through the emulated viewer."""

from contextlib import ExitStack, contextmanager
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import Mock, patch

import h5py
import numpy as np
from PyQt5.QtGui import QCloseEvent
from PyQt5.QtCore import QAbstractAnimation, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QDialogButtonBox, QFileDialog, QMessageBox, QPushButton

import avantes_dual_viewer as api


class ViewerWorkflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.context = ExitStack()
        self.addCleanup(self.context.close)
        self.folder = Path(self.context.enter_context(TemporaryDirectory()))
        self.context.enter_context(patch.dict(os.environ, AVANTES_EMULATOR="1", AVANTES_DEMO_KINETICS="1",
                                               AVANTES_RECOVERY_DIRECTORY=str(self.folder / "recovery")))
        self.context.enter_context(patch.object(api, "DEFAULT_SETTINGS_JSON", self.folder / "settings.json"))
        self.context.enter_context(patch.object(api.AvantesDualViewer, "setup_logging",
                                                 lambda viewer: setattr(viewer, "logger", logging.getLogger("workflow"))))
        self.info = self.context.enter_context(patch.object(QMessageBox, "information"))
        self.error = self.context.enter_context(patch.object(QMessageBox, "critical"))
        self.warning = self.context.enter_context(patch.object(QMessageBox, "warning"))
        self.window = api.AvantesDualViewer()
        self.addCleanup(self.close_window)
        self.window.show()
        self.window.save_folder_input.setText(str(self.folder))

    def close_window(self):
        self.wait(lambda: self.window.current_measurement_role is None and self.window.analysis_worker is None)
        self.window.close()
        QTest.qWait(50)

    def wait(self, ready, timeout=10):
        until = monotonic() + timeout
        while not ready() and monotonic() < until:
            QTest.qWait(20)
        self.assertTrue(ready(), self.window.statusBar().currentMessage())

    def click_modal(self, text=None, standard=None, edit=None):
        def click():
            dialog = self.app.activeModalWidget()
            if dialog is None:
                QTimer.singleShot(15, click)
                return
            if edit is not None:
                edit(dialog)
            if standard is not None:
                dialog.findChild(QDialogButtonBox).button(standard).click()
            elif text is not None:
                next(button for button in dialog.buttons() if button.text() == text).click()
        QTimer.singleShot(0, click)

    @contextmanager
    def select_message_box(self, text):
        """Select a custom button without relying on the platform's native modal loop."""
        dialog = Mock()
        buttons = {}
        dialog.addButton.side_effect = lambda label, role: buttons.setdefault(label, object())
        dialog.clickedButton.side_effect = lambda: buttons[text]
        constructor = Mock(return_value=dialog, wraps=QMessageBox)
        with patch.object(api, "QMessageBox", constructor):
            yield dialog

    def prepare(self):
        viewer = self.window
        self.wait(lambda: viewer.spec1_widget.spec and viewer.spec2_widget.spec)
        viewer.measure_background()
        self.assertIn("sample name first", self.info.call_args.args[-1])
        viewer.save_name_input.setText("workflow")
        viewer.sample_comment_input.setPlainText("Sample notes\nSecond line")
        viewer.measure_background()
        self.assertIn("required sample fields", self.info.call_args.args[-1])
        viewer.measured_volume_spin.setValue(2)
        viewer.aperture_diameter_spin.setValue(8)
        viewer.cell_type_combo.setCurrentIndex(1)
        viewer.reference_same_cell_check.setChecked(False)
        viewer.reference_path_spin.setValue(7)
        viewer.reference_cell_type_combo.setCurrentIndex(2)
        viewer.ref_blocks_spin.setValue(1)
        viewer.set_arduino_frequency_hz(100)
        viewer.collection_rate_spin.setValue(0.4)
        for role in ("background", "empty", "reference"):
            viewer.measure_calibration(role)
            self.wait(lambda: role in viewer.calibration_blocks and viewer.current_measurement_role is None)
            if role != "background":
                viewer.set_calibration_zero(role)
                self.assertTrue(viewer.preparation_run.has_preparation_zero(role))
        return viewer.preparation_run.path

    def test_settings_roundtrip_and_dialogs(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        self.click_modal(standard=QDialogButtonBox.Ok, edit=lambda dialog: dialog.frequency_spin.setValue(50))
        viewer.open_collection_settings()
        self.assertEqual(viewer.arduino_frequency_hz, 50)
        viewer.spec1_widget.trigger_combo.setCurrentIndex(0)
        viewer.od_x_auto_check.setChecked(False)
        viewer.od_y_auto_check.setChecked(False)
        viewer.od_x_min_spin.setValue(310)
        viewer.od_x_max_spin.setValue(500)
        viewer.od_y_min_spin.setValue(0)
        viewer.od_y_max_spin.setValue(2)
        viewer.track_wavelength_spin.setValue(340)
        path = self.folder / "export.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            viewer.save_settings_json_as()
        self.assertTrue(path.exists())
        viewer.spec1_widget.averages_spin.setValue(2)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            viewer.load_settings_json()
        self.assertEqual(viewer.get_detector_average_count(), 40)
        self.assertEqual(viewer.track_wavelength_spin.value(), 340)
        self.assertFalse(viewer.od_x_auto_check.isChecked())
        viewer.apply_settings_dict({"reference_background": {"averages": 9},
                                    "spectrometers": {"1": {"averages": 2}, "2": {"averages": 100}}})
        self.assertEqual(viewer.get_detector_average_count(), 40)
        self.assertEqual(viewer.spec1_widget.averages_spin.value(), 40)
        self.assertEqual(viewer.spec2_widget.averages_spin.value(), 40)
        viewer.update_settings_json()
        self.assertTrue(viewer.settings_json_path.exists())
        broken = self.folder / "broken.json"
        broken.write_text("{", encoding="utf8")
        viewer.load_settings_from_file(broken, show_message=True)
        self.assertIn("Failed to load", self.error.call_args.args[-1])
        viewer.write_settings_json(self.folder, show_message=True)
        self.assertIn("Failed to save", self.error.call_args.args[-1])
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.folder)):
            viewer.browse_save_folder()
        self.assertEqual(viewer.save_folder_input.text(), str(self.folder))
        self.click_modal(standard=QDialogButtonBox.Ok, edit=lambda dialog: next(
            check for check in dialog.findChildren(QCheckBox) if check.text() == "Dose rate is known"
        ).setChecked(True))
        viewer.edit_exposure_setup()
        self.assertIn("dose_rate_gy_h", viewer.exposure_setup)
        viewer.set_probe_volume(1.5)
        self.assertEqual(viewer.exposure_setup["probe_volume_ml"], 1.5)
        viewer.set_probe_volume(0)
        self.assertNotIn("probe_volume_ml", viewer.exposure_setup)
        viewer.open_wavelength_tracker()
        self.assertIn("measure reference", self.warning.call_args.args[-1])
        viewer.export_data()
        self.assertIn("No measurement data", self.warning.call_args.args[-1])

    def test_collapsing_metadata_frees_plot_height_and_preserves_input(self):
        viewer = self.window
        viewer.measured_volume_spin.setValue(2.5)
        QTest.qWait(20)
        original_plot_height = viewer.plot_od.height()
        data_group = viewer.save_name_input.parentWidget()
        metadata_panel = viewer.sample_metadata_toggle.parentWidget()
        run_group = viewer.loaded_collection_label.parentWidget()
        self.assertLess(data_group.x(), metadata_panel.x())
        self.assertLess(metadata_panel.x(), run_group.x())
        self.assertIs(viewer.show_mcr_btn.parentWidget(), data_group)
        self.assertIs(viewer.new_run_btn.parentWidget(), data_group)
        self.assertIs(viewer.pause_collection_btn.parentWidget(), run_group)
        self.assertIs(viewer.add_blank_btn.parentWidget(), run_group)
        self.assertIs(viewer.irradiation_btn.parentWidget(), run_group)
        self.assertIs(viewer.collection_countdown_label.parentWidget(), run_group)

        viewer.sample_metadata_toggle.click()
        QTest.qWait(20)
        self.assertFalse(viewer.measured_volume_spin.isVisible())
        self.assertFalse(viewer.reference_same_cell_check.isVisible())
        self.assertGreaterEqual(viewer.plot_od.height(), original_plot_height)
        self.assertTrue(viewer.show_od_map_btn.isVisible())
        self.assertTrue(viewer.irradiation_btn.isVisible())
        self.assertFalse(viewer.check_sample_metadata())
        self.assertTrue(viewer.sample_metadata_toggle.isChecked())
        self.assertTrue(viewer.measured_volume_spin.isVisible())
        self.assertEqual(viewer.measured_volume_spin.value(), 2.5)
        limits = next(button for button in viewer.findChildren(QPushButton) if button.text() == "OD Plot Limits")
        for control in (viewer.track_wavelength_spin, viewer.track_wl_btn, viewer.continuous_btn,
                        viewer.export_btn, viewer.clear_btn):
            self.assertLessEqual(abs(control.geometry().center().y() - limits.geometry().center().y()), 1)

    def test_resume_calibration_reanalysis_and_exports(self):
        path = self.prepare()
        viewer = self.window
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            viewer.load_collection_hdf5()
        self.assertTrue(viewer.reference_zero_selected)
        self.assertTrue(viewer.empty_zero_selected)
        self.assertEqual(viewer.sample_comment_input.toPlainText(), "Sample notes\nSecond line")
        self.click_modal(standard=QDialogButtonBox.Close)
        viewer.inspect_calibration_history()
        viewer.open_wavelength_tracker()
        tracker = viewer.wavelength_tracker_window
        tracker.export_time_series()
        self.assertIn("No time series", self.warning.call_args.args[-1])
        viewer.track_wavelength_spin.setValue(340)
        viewer.open_wavelength_tracker()
        self.assertEqual(tracker.target_wavelength, 340)
        viewer.toggle_continuous_readout()
        self.wait(lambda: len(tracker.time_history) >= 1)
        viewer.toggle_continuous_readout()
        self.wait(lambda: viewer.current_measurement_role is None)
        dest = self.folder / "wavelength.csv"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(dest), "")):
            tracker.export_time_series()
        self.assertIn("OD@340.0nm", dest.read_text())
        viewer.export_data()
        self.assertTrue(list(self.folder.glob("*_OD.csv")))
        viewer.toggle_data_collection()
        self.wait(lambda: viewer.collection_point_index >= 4)
        marker = viewer.irradiation_btn
        was_on = marker.isChecked()
        for on in (not was_on, was_on, False):
            if marker.isChecked() != on:
                marker.click()
            self.assertFalse(marker.text())
            self.assertEqual(viewer.collection_run.irradiation_state()[1], on)
            self.assertEqual(marker.accessibleName(), "Radiation present" if on else "Radiation absent")
            self.assertEqual(marker.pulse.state(), QAbstractAnimation.Running if on else QAbstractAnimation.Stopped)
            if on:
                icon = marker.icon().cacheKey()
                QTest.qWait(70)
                self.assertNotEqual(marker.icon().cacheKey(), icon)
        viewer.toggle_collection_pause()
        self.wait(lambda: viewer.current_measurement_role is None)
        for role in ("background", "empty"):
            viewer.measure_calibration(role)
            self.wait(lambda: viewer.current_measurement_role is None and viewer.calibration_capture is None)
            self.assertIn("check saved", viewer.blank_status.text())
        viewer.add_reference()
        self.wait(lambda: viewer.current_measurement_role is None and viewer.calibration_capture is None)
        viewer.toggle_collection_pause()
        self.wait(lambda: viewer.collection_point_index >= 6)
        viewer.toggle_data_collection()
        self.wait(lambda: viewer.current_measurement_role is None)
        viewer.add_reference()
        self.wait(lambda: viewer.current_measurement_role is None and viewer.calibration_capture is None)
        before = viewer.collection_point_index
        with self.select_message_box("Check Calibration"):
            viewer.toggle_data_collection()
        self.assertIn("Check Background", viewer.blank_status.text())
        with self.select_message_box("New Segment"):
            viewer.toggle_data_collection()
        self.wait(lambda: viewer.collection_point_index > before)
        viewer.toggle_data_collection()
        self.wait(lambda: viewer.current_measurement_role is None)
        with h5py.File(path, "r") as file:
            self.assertTrue(list(file["entry/acquisition_segments"]))
        viewer.recalculate_blank_od()
        self.wait(lambda: viewer.analysis_worker is None)
        self.click_modal(standard=QDialogButtonBox.Ok)
        with patch.object(api, "show_mcr_dialog", return_value=False) as result:
            viewer.run_mcr()
            self.wait(lambda: viewer.analysis_worker is None)
            self.assertTrue(result.called)
            viewer.show_latest_mcr()
            self.assertGreaterEqual(result.call_count, 2)
        self.assertIsNotNone(viewer.load_latest_mcr())
        self.click_modal(text=None, standard=None, edit=lambda dialog: next(
            button for button in dialog.findChild(QDialogButtonBox).buttons() if button.text() == "Recalculate OD"
        ).click())
        viewer.inspect_calibration_history()
        self.wait(lambda: viewer.analysis_worker is None)
        self.assertEqual(viewer.od_heatmap_window.od_source.currentData(), "od_reprocessed")
        self.assertFalse(self.error.called, self.error.call_args)

    def test_dat_open_and_selection(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        dat = self.folder / "legacy.dat"
        dat.write_text("time_s\t300\t310\n0\t0.1\t0.2\n1\t0.2\t0.3\n", encoding="utf8")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(dat), "")):
            viewer.load_collection_dat()
        np.testing.assert_allclose(viewer.od_heatmap_window.heatmap, [[0.1, 0.2], [0.2, 0.3]])
        self.assertEqual(viewer.get_resume_collection_time_offset([0, 1]), 2)
        for button, expected in (("Resume", "resume"), ("Start New", "new"), ("Cancel", None)):
            with self.select_message_box(button):
                self.assertEqual(viewer.ask_collection_start_mode(dat, 2), expected)
        dat.write_text("invalid\n", encoding="utf8")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(dat), "")):
            viewer.load_collection_dat()
        self.assertIn("Expected first header", self.error.call_args.args[-1])

    def test_recover_original_and_fallback_then_wait_for_continue(self):
        path = self.prepare()
        viewer = self.window
        viewer.toggle_data_collection()
        self.wait(lambda: viewer.collection_point_index >= 2)
        viewer.toggle_collection_pause()
        self.wait(lambda: viewer.current_measurement_role is None)
        run = viewer.collection_run
        viewer.arm_recovery(run)
        state = viewer.recovery.load()
        viewer.pending_recovery = state
        viewer.recover_collection()
        self.assertEqual(viewer.collection_run.path, path)
        self.assertFalse(viewer.data_collection_active)
        self.assertTrue(viewer.dose_timeline_interrupted)
        self.assertIn("Select Start DC", viewer.statusBar().currentMessage())
        self.assertTrue(viewer.has_reference)
        self.assertTrue(viewer.has_background)
        with patch.object(api.AvantesRun, "validate_continuation", side_effect=OSError("File unavailable")), self.assertLogs(
            "workflow", level="ERROR",
        ):
            viewer.pending_recovery = state
            viewer.recover_collection()
        self.assertNotEqual(viewer.collection_run.path, path)
        self.assertTrue(viewer.recovery.load()["fallback_used"])
        self.assertFalse(viewer.data_collection_active)
        self.assertTrue(viewer.has_reference)
        with patch.dict(os.environ, AVANTES_SUPERVISED="1"), patch.object(api.QApplication, "exit") as app_exit:
            viewer.recovery_active = True
            self.assertFalse(viewer.restart_active_collection("write failure", new_segment=True))
            viewer.recovery.write(dict(state, fallback_used=False))
            self.assertTrue(viewer.restart_active_collection("write failure", new_segment=True))
            self.assertTrue(viewer.recovery.load()["new_segment"])
            app_exit.assert_called_once_with(75)
        viewer.handle_session_end(None)
        self.assertTrue(viewer.system_session_ending)
        self.assertTrue(viewer.disarm_recovery())

    def test_busy_and_failed_hardware_do_not_start_new_capture(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        with patch.object(viewer.arduino, "set_mode", return_value=False):
            viewer.arduino.stop_all()
            with patch.object(viewer, "is_lamp_enabled", return_value=True):
                self.assertFalse(viewer.set_avantes_only())
            with patch.object(viewer, "is_lamp_enabled", return_value=False), patch.object(
                viewer, "is_avantes_enabled", return_value=False,
            ):
                self.assertFalse(viewer.set_lamp_on())
                self.assertFalse(viewer.set_avantes_only())
            viewer.set_arduino_off()
        self.assertIn("Error", viewer.arduino_status_label.text())
        with patch.object(viewer.arduino, "is_connected", return_value=False):
            viewer.auto_start_continuous()
        self.assertIn("Not Connected", viewer.arduino_status_label.text())
        for mode, state in (("OFF", "OFF"), ("ONLY AVANTES", "Avantes Only"), ("LAMP AND AVANTES", "Lamp + Avantes")):
            viewer.arduino.set_mode(mode)
            viewer.auto_start_continuous()
            self.assertIn(state, viewer.arduino_status_label.text())
        self.assertTrue(viewer.is_lamp_enabled(poll=True))
        self.assertTrue(viewer.is_avantes_enabled(poll=True))
        viewer.set_arduino_off()
        viewer.current_measurement_role = "collection"
        try:
            self.assertFalse(viewer.single_measurement())
            viewer.stop_measurement()
            self.assertIn("Capture stopped", viewer.statusBar().currentMessage())
            viewer.load_settings_from_file(self.folder / "bad.json")
            self.assertIn("Stop acquisition", viewer.statusBar().currentMessage())
        finally:
            viewer.current_measurement_role = None
        with patch.object(viewer.spec2_widget, "get_measurement_config", return_value=None), self.assertLogs(
            "workflow", level="ERROR",
        ):
            self.assertFalse(viewer.single_measurement())
        self.assertIn("Failed to create measurement", self.error.call_args.args[-1])

    def test_collection_retains_failed_rows_and_defers_close(self):
        path = self.prepare()
        viewer = self.window
        viewer.toggle_data_collection()
        self.wait(lambda: viewer.collection_point_index > 0)
        viewer.toggle_collection_pause()
        self.wait(lambda: viewer.current_measurement_role is None)
        run = viewer.collection_run
        with patch.object(viewer.spec1_widget.spec, "prepare_measure", side_effect=OSError("detector unplugged")):
            viewer.toggle_collection_pause()
            self.wait(lambda: viewer.collection_paused and viewer.current_measurement_role is None)
        with h5py.File(path, "r") as file:
            self.assertEqual(file["entry/instrument/detector_1/readout_ok"][-1], 0)
            self.assertTrue(np.isnan(file["entry/raw_ch1/data"][-1]).all())
        with patch.object(run, "append", side_effect=OSError("volume full")):
            viewer.toggle_collection_pause()
            self.wait(lambda: not viewer.data_collection_active and viewer.current_measurement_role is None)
            self.assertIn("HDF5 write failed", self.error.call_args.args)
        self.assertEqual(viewer.collection_run.path, path)
        viewer.continuous_mode = True
        with patch.object(viewer.spec2_widget, "spec", None):
            self.assertFalse(viewer.single_measurement())
        self.assertFalse(viewer.continuous_mode)
        self.assertIn("Both spectrometers must be connected", viewer.statusBar().currentMessage())
        viewer.measurement_metadata = dict(utc_s=0)
        viewer.current_measurement_role = "manual"
        viewer.measurement_thread = Mock(diagnostics={})
        viewer.on_measurement_error("unplugged")
        self.assertIn("unplugged", viewer.statusBar().currentMessage())
        self.assertFalse(viewer.close())
        self.assertTrue(viewer.closing_requested)
        viewer.on_measurement_finished()
        self.wait(lambda: not viewer.isVisible())

    def test_archive_errors_stop_only_the_requested_operation(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        viewer.show_latest_mcr()
        self.assertIn("No MCR-ALS", viewer.statusBar().currentMessage())
        viewer.inspect_calibration_history()
        viewer.run_mcr()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.folder / "missing.h5"), "")):
            viewer.load_collection_hdf5()
        self.assertIn("Open HDF5", self.error.call_args.args)
        viewer.current_measurement_role = "manual"
        viewer.load_collection_hdf5()
        viewer.inspect_calibration_history()
        viewer.current_measurement_role = None
        self.assertIsNone(viewer.collection_run)
        from test_live_archive import make_archive
        archive = make_archive(self.folder / "archive.h5")
        with h5py.File(archive.path, "r+") as file:
            file.attrs.modify("calibration_pending", False)
        viewer.load_collection_hdf5_file(archive.path)
        self.assertEqual(viewer.collection_run.path, archive.path)
        self.assertTrue(viewer.od_heatmap_window.isVisible())
        viewer.show_od_map_btn.click()
        self.assertFalse(viewer.od_heatmap_window.isVisible())
        self.assertFalse(viewer.has_reference)
        self.assertTrue(viewer.check_sample_metadata(require_reference=True))
        with patch.object(viewer.collection_run, "mark_irradiation", side_effect=OSError("blocked")):
            viewer.toggle_irradiation_marker()
        self.assertIn("blocked", self.warning.call_args.args)
        viewer.start_run_analysis(lambda run: run.upgrade(self.folder / "other.h5"), "Test failure")
        self.wait(lambda: viewer.analysis_worker is None)
        self.assertIn("Only version 1", self.warning.call_args.args[-1])
        viewer.continuous_mode = True
        with patch.object(viewer, "ensure_standard_run", side_effect=OSError("locked")):
            viewer.recalculate_blank_od()
        self.assertIn("locked", self.error.call_args.args)
        self.assertFalse(viewer.continuous_mode)
        self.click_modal(standard=QDialogButtonBox.Cancel)
        viewer.run_mcr()

    def test_lamp_scheduling_and_rate_changes(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        viewer.data_collection_active = True
        viewer.has_reference = True
        viewer.has_background = True
        viewer.collection_point_start_time = api.time.time()
        viewer.lamp_warmup_seconds = 1
        viewer.lamp_min_off_seconds = 2
        viewer.set_lamp_on()
        viewer.collection_rate_spin.setValue(8)
        self.assertTrue(viewer.lamp_warmup_timer.isActive())
        self.assertIn("Lamp in", viewer.collection_countdown_label.text())
        self.assertFalse(viewer.is_lamp_enabled())
        viewer.prepare_lamp_for_collection()
        self.assertTrue(viewer.is_lamp_enabled())
        viewer.lamp_min_off_seconds = 60
        viewer.collection_rate_spin.setValue(6)
        self.assertIn("Lamp on", viewer.collection_countdown_label.text())
        viewer.set_lamp_off()
        self.assertTrue(viewer.is_lamp_enabled())
        self.assertEqual(viewer.format_seconds_for_countdown(3661), "1:01:01")
        viewer.set_collection_state(active=False, paused=False)
        self.assertFalse(viewer.collection_timer.isActive())

    def test_live_preview_rate_uses_fixed_averages_for_both_trigger_modes(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        self.assertEqual(viewer.get_live_preview_interval_ms(), 1000)
        self.assertEqual(viewer.get_collection_min_rate_s(), 1)
        self.assertTrue(viewer.set_arduino_frequency_hz(80))
        self.assertEqual(viewer.get_live_preview_interval_ms(), 500)
        self.assertEqual(viewer.get_collection_min_rate_s(), 0.5)

        viewer.measured_volume_spin.setValue(2)
        viewer.aperture_diameter_spin.setValue(8)
        viewer.cell_type_combo.setCurrentIndex(1)
        viewer.toggle_continuous_readout()
        self.assertEqual(viewer.continuous_timer.interval(), 500)
        viewer.spec2_widget.trigger_combo.setCurrentIndex(0)
        self.assertEqual(viewer.spec1_widget.trigger_combo.currentIndex(), 0)
        viewer.spec2_widget.integration_spin.setValue(20)
        self.assertEqual(viewer.continuous_timer.interval(), 800)
        self.assertEqual(viewer.get_collection_min_rate_s(), 0.8)
        viewer.toggle_continuous_readout()
        self.assertFalse(viewer.continuous_timer.isActive())

    def test_busy_or_failed_live_preview_capture(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        with patch.object(viewer, "measurement_thread", Mock(isRunning=Mock(return_value=True))), patch.object(
            viewer, "single_measurement",
        ) as capture:
            viewer.continuous_measurement()
            capture.assert_not_called()
        with patch.object(viewer.spec1_widget, "get_measurement_config", return_value=None):
            self.assertFalse(viewer.single_measurement())
            self.assertIn("Failed to create measurement configuration", self.error.call_args.args)
            viewer.continuous_mode = True
            viewer.update_live_preview_interval()
            self.assertFalse(viewer.single_measurement())
        self.assertFalse(viewer.continuous_mode)
        self.assertFalse(viewer.continuous_timer.isActive())
        self.assertIn("Could not start acquisition", viewer.statusBar().currentMessage())

    def test_process_entry_uses_english_and_exits_when_lock_is_held(self):
        """Exercise the startup callable without creating a second QApplication."""
        fake = Mock()
        fake.commitDataRequest.connect.return_value = None
        fake.exec_.return_value = 0
        facade = Mock(return_value=fake)
        window = Mock()
        with patch.object(api, "QApplication", facade), patch.object(api, "AvantesDualViewer", return_value=window):
            with self.assertRaises(SystemExit) as exit_status:
                api.main()
            self.assertEqual(exit_status.exception.code, 0)
            self.assertEqual(api.QLocale().name(), "en_US")
            window.show.assert_called_once()
            with patch.object(api, "QLockFile", return_value=Mock(tryLock=Mock(return_value=False))), patch("sys.stderr"):
                api.main()
            window.show.assert_called_once()

    def test_retake_abort_and_reject_invalid_preparation(self):
        path = self.prepare()
        viewer = self.window
        run = viewer.preparation_run
        viewer.ref_blocks_spin.setValue(2)
        viewer.measure_reference()
        self.wait(lambda: viewer.current_measurement_role == "reference")
        viewer.stop_measurement()
        self.wait(lambda: viewer.current_measurement_role is None)
        self.assertTrue(run.has_preparation_zero("reference"))
        viewer.measure_background()
        self.wait(lambda: viewer.current_measurement_role is None and viewer.calibration_capture is None)
        self.assertFalse(run.has_preparation_zero("reference"))
        self.assertFalse(viewer.reference_zero_selected)
        with h5py.File(path, "r") as file:
            self.assertTrue(any(not capture.attrs["complete"] for capture in file["entry/calibration_captures"].values()))
        viewer.spec1_widget.integration_spin.setValue(3)
        viewer.set_calibration_zero("empty")
        self.assertIn("Restore the detector settings", viewer.statusBar().currentMessage())
        viewer.toggle_data_collection()
        self.assertIn("Restore the integration times", self.error.call_args.args[-1])
        viewer.spec1_widget.integration_spin.setValue(1)
        with patch.object(run, "set_prepared_exposure", side_effect=OSError("file locked")):
            viewer.set_probe_volume(3)
        self.assertIn("file locked", self.warning.call_args.args)
        viewer.new_named_run()
        with self.assertRaisesRegex(ValueError, "valid run filename"):
            viewer.save_name_input.setText("a/b")
            viewer.open_preparation_run()
        viewer.save_name_input.setText(path.stem)
        with self.assertRaisesRegex(ValueError, "already exists"):
            viewer.open_preparation_run()

    def test_failed_calibration_retains_original_and_reports_failures(self):
        self.prepare()
        viewer = self.window
        run = viewer.preparation_run
        with patch.object(viewer, "set_lamp_and_avantes", return_value=False):
            viewer.measure_reference()
        self.assertIsNone(viewer.calibration_capture)
        self.assertIn("Could not set the lamp", self.error.call_args.args[-1])
        self.assertTrue(run.has_preparation_zero("reference"))
        with patch.object(run, "append_capture_block", side_effect=OSError("no space")):
            viewer.measure_reference()
            self.wait(lambda: viewer.current_measurement_role is None)
        self.assertIn("no space", self.error.call_args.args[-1])
        self.assertTrue(run.has_preparation_zero("reference"))
        with patch.object(run, "set_preparation_zero", side_effect=OSError("no space")):
            viewer.set_calibration_zero("empty")
        self.assertIn("Save calibration zero", self.error.call_args.args)
        with patch.object(viewer.spec1_widget.spec, "get_data", side_effect=OSError("channel offline")):
            viewer.measure_reference()
            self.wait(lambda: viewer.current_measurement_role is None)
        self.assertIn("Incomplete readout", viewer.statusBar().currentMessage())
        self.assertTrue(run.has_preparation_zero("reference"))

    def test_pause_resume_guards_and_reference_error(self):
        self.prepare()
        viewer = self.window
        viewer.toggle_data_collection()
        self.wait(lambda: viewer.collection_point_index >= 1)
        viewer.toggle_collection_pause()
        self.wait(lambda: viewer.current_measurement_role is None)
        run = viewer.collection_run
        with patch.object(viewer, "arm_recovery", side_effect=OSError("checkpoint unavailable")):
            viewer.toggle_collection_pause()
        self.assertTrue(viewer.collection_paused)
        self.assertIn("checkpoint unavailable", self.error.call_args.args)
        with patch.object(run, "add_blank", side_effect=ValueError("bad reference")):
            viewer.add_reference()
            self.wait(lambda: viewer.current_measurement_role is None)
        self.assertIn("Correction failed: bad reference", viewer.blank_status.text())
        with patch.object(run, "append_event", side_effect=OSError("event write blocked")):
            self.assertFalse(viewer.log_run_event("test"))
        self.assertFalse(viewer.collection_paused)
        self.assertIn("event write blocked", self.error.call_args.args)

    def test_import_dat_continues_at_saved_time_with_raw_provenance(self):
        self.prepare()
        viewer = self.window
        run = viewer.preparation_run
        grid = viewer.spec1_widget.wavelengths
        viewer.od_heatmap_wavelengths = grid
        viewer.od_heatmap_times = [0., 1.]
        viewer.od_heatmap_rows = [np.zeros_like(grid), np.full_like(grid, 0.2)]
        viewer.collection_file_path = self.folder / "previous.dat"
        with self.select_message_box("Resume"):
            viewer.toggle_data_collection()
        self.wait(lambda: viewer.collection_point_index >= 3)
        viewer.toggle_data_collection()
        self.wait(lambda: viewer.current_measurement_role is None)
        with h5py.File(run.path, "r") as file:
            self.assertIn("legacy_dat", file["entry/acquisition/metadata_json"].asstr()[1])
            self.assertTrue(np.isnan(file["entry/raw_ch1/data"][1]).all())
            np.testing.assert_allclose(file["entry/od_live/delta_od"][1], 0.2)
            self.assertGreaterEqual(file["entry/acquisition/time"][2], 2)

    def test_legacy_upgrade_in_viewer_and_save_uses_unique_name(self):
        from test_hdf5_contracts import legacy_file
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        run = legacy_file(self.folder / "legacy.h5")
        collision = run.path.with_name("legacy_v2.h5")
        collision.write_bytes(b"existing")
        viewer.load_collection_hdf5_file(run.path)
        upgraded = viewer.ensure_standard_run()
        self.assertEqual(upgraded.path.name, "legacy_v2_001.h5")
        self.assertEqual(collision.read_bytes(), b"existing")
        self.assertEqual(viewer.collection_run.path, upgraded.path)
        viewer.load_collection_hdf5_file(upgraded.path)
        self.assertEqual(viewer.collection_point_index, 3)
        self.assertFalse(viewer.check_sample_metadata(require_reference=True))
        self.assertIn("New Experiment", self.info.call_args.args[-1])
        self.assertEqual(viewer.get_resume_collection_time_offset([]), 0)
        self.assertEqual(viewer.get_resume_collection_time_offset([15, 15]), 15 + viewer.collection_rate_spin.value())
        self.assertEqual(viewer.get_resume_collection_time_offset([15]), 15 + viewer.collection_rate_spin.value())

    def test_failed_preview_export_and_reference_checks(self):
        self.prepare()
        viewer = self.window
        viewer.open_wavelength_tracker()
        viewer.toggle_continuous_readout()
        viewer.continuous_measurement()
        self.wait(lambda: viewer.current_measurement_role is None)
        viewer.stop_live_preview()
        with patch("avantes_dual_viewer.np.savetxt", side_effect=OSError("disk full")):
            viewer.export_data()
            self.assertIn("disk full", self.error.call_args.args[-1])
            tracker = viewer.wavelength_tracker_window
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(self.folder / "track.csv"), "")):
                tracker.export_time_series()
            self.assertIn("disk full", self.error.call_args.args[-1])
        with patch.object(viewer.preparation_run, "append_preview_block", side_effect=OSError("disk full")):
            viewer.single_measurement()
            self.wait(lambda: viewer.current_measurement_role is None)
        self.assertIn("Save preview", self.warning.call_args.args)
        with patch.object(viewer, "calculate_optical_density", side_effect=ValueError("bad counts")):
            viewer.single_measurement()
            self.wait(lambda: viewer.current_measurement_role is None)
        with h5py.File(viewer.preparation_run.path, "r") as file:
            self.assertTrue(list(file["entry/preview_captures"]))

    def test_collection_start_and_rate_guards(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        viewer.save_name_input.setText("untested")
        viewer.collection_rate_spin.setValue(0.1)
        viewer.toggle_data_collection()
        self.assertIn("Rate Too Short", self.warning.call_args.args)
        with patch.object(viewer.spec1_widget, "spec", None):
            viewer.toggle_data_collection()
        self.assertIn("Connect both spectrometers", self.warning.call_args.args[-1])
        viewer.toggle_data_collection()
        self.assertIn("complete calibration", viewer.statusBar().currentMessage())
        viewer.current_measurement_role = "manual"
        viewer.toggle_data_collection()
        self.assertFalse(viewer.data_collection_active)
        viewer.current_measurement_role = None
        viewer.prepare_lamp_for_collection()
        with patch.object(viewer.arduino, "get_state", side_effect=OSError("offline")):
            self.assertEqual(viewer.get_arduino_state(), (False, False))
        with patch.object(viewer.arduino, "set_frequency_hz", return_value=False):
            self.assertFalse(viewer.set_arduino_frequency_hz(20))
        with patch.object(viewer.arduino, "get_frequency_hz", side_effect=OSError("offline")):
            viewer.sync_arduino_frequency_from_controller()

    def test_invalid_recovery_checkpoint_does_not_begin_measurement(self):
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        viewer.pending_recovery = dict(path=str(self.folder / "missing.h5"), checkpoint=str(self.folder / "missing-checkpoint.h5"))
        viewer.recover_collection()
        self.assertIsNone(viewer.pending_recovery)
        self.assertFalse(viewer.data_collection_active)
        self.assertIn("Automatic recovery stopped", viewer.statusBar().currentMessage())
        viewer.recovery_active = True
        with patch.object(viewer.recovery, "disarm", side_effect=OSError("locked")):
            self.assertFalse(viewer.disarm_recovery())
        self.assertIn("Could not clear", viewer.statusBar().currentMessage())

    def test_log_messages_are_written_as_utf8(self):
        """Use actual handlers in a temporary folder without reconfiguring global logging."""
        fake_module = self.folder / "viewer.py"
        root = logging.getLogger("test.gamma.log")
        root.setLevel(logging.INFO)
        original = api._bind_avantes_dual_viewer_methods_on_measurement_complete(api)["setup_logging"]

        def install_handlers(*, handlers, **unused):
            for handler in handlers:
                root.addHandler(handler)

        from types import SimpleNamespace
        from io import BytesIO
        try:
            for supported in (True, False):
                buffer = BytesIO()
                stream = Mock() if supported else SimpleNamespace(buffer=buffer)
                facade = Mock(wraps=logging)
                facade.basicConfig.side_effect = install_handlers
                facade.getLogger.return_value = root
                with patch.object(api, "__file__", str(fake_module)), patch.object(
                    api, "sys", SimpleNamespace(stdout=stream),
                ), patch.object(api, "logging", facade):
                    original(self.window)
                    root.info("Wavelength λ = 304 nm")
                for handler in list(root.handlers):
                    root.removeHandler(handler)
                    handler.close()
            output = next((self.folder / "logs").glob("*.log")).read_text(encoding="utf-8")
            self.assertIn("Wavelength λ = 304 nm", output)
        finally:
            for handler in list(root.handlers):
                root.removeHandler(handler)
                handler.close()

    def test_shutdown_retains_resume_checkpoint_and_logs_session_end(self):
        path = self.prepare()
        viewer = self.window
        # Leave time between points to exercise shutdown while the detector is idle.
        viewer.collection_rate_spin.setValue(2)
        viewer.toggle_data_collection()
        self.wait(lambda: viewer.collection_point_index >= 1 and viewer.current_measurement_role is None)
        viewer.handle_session_end(None)
        self.assertTrue(viewer.recovery_active)
        event = QCloseEvent()
        viewer.closeEvent(event)
        self.assertTrue(event.isAccepted())
        self.assertIsNotNone(viewer.recovery.load())
        with h5py.File(path, "r") as file:
            self.assertIn("system_session_end", file["entry/events/metadata_json"].asstr()[-1])
        viewer.set_collection_state(active=False, paused=False)
        viewer.disarm_recovery()

    def test_saved_mcr_refit_preserves_selected_options(self):
        from test_live_archive import make_archive
        from avantes_analysis import fit_mcr
        viewer = self.window
        self.wait(lambda: viewer.spec2_widget.spec)
        archive = make_archive(self.folder / "refit.h5")
        with h5py.File(archive.path, "r+") as file:
            file.attrs.modify("calibration_pending", False)
        viewer.load_collection_hdf5_file(archive.path, show_map=False)
        fit_mcr(archive, 1, subtract_first=True, signed_spectra=True)
        archive.recalculate()
        with patch.object(viewer, "run_mcr") as fit:
            viewer.show_mcr()
            fit.assert_called_once()
            self.assertTrue(viewer.mcr_options["signed_spectra"])
            self.assertTrue(viewer.mcr_options["subtract_first"])
            fit.reset_mock()
            with patch.object(api, "show_mcr_dialog", return_value=True):
                viewer.show_mcr_result(viewer.load_latest_mcr())
            fit.assert_called_once()

    def test_reference_import_shows_specific_error_for_mismatched_hardware(self):
        path = self.prepare()
        viewer = self.window
        with patch.object(viewer, "match_run_hardware", return_value=False):
            with self.assertRaisesRegex(ValueError, "spectrometers used for calibration"):
                viewer.load_collection_hdf5_file(path)
        self.assertEqual(viewer.preparation_run.path, path)
        viewer.current_measurement_role = "manual"
        viewer.calculate_fricke_dose_rate()
        viewer.current_measurement_role = None
        with patch("avantes_dual_viewer_methods_analysis.FrickeDoseRateDialog") as dialog:
            viewer.calculate_fricke_dose_rate()
            dialog.return_value.exec_.assert_called_once()
