"""Exercise analysis errors and recovery of controls in Qt."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

import h5py
import numpy as np
from PyQt5.QtCore import QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QMainWindow, QMessageBox

from avantes_analysis import fit_mcr, read_mcr
from avantes_analysis_task import RunAnalysisThread
from avantes_data_window import LiveMCRWindow
from avantes_fricke_view import FrickeDoseRateDialog
from avantes_mcr_view import show_mcr_dialog
from test_live_archive import make_archive


class AnalysisDialogs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def wait(self, predicate):
        deadline = monotonic() + 10
        while not predicate() and monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(predicate())

    def test_fricke_manual_intervals_and_bad_input(self):
        with TemporaryDirectory() as directory:
            archive = make_archive(Path(directory) / "fricke.h5")
            dialog = FrickeDoseRateDialog(None, directory, RunAnalysisThread)
            try:
                dialog.show()
                dialog.calculate()
                self.assertIsNone(dialog.worker)
                with patch.object(QFileDialog, "getOpenFileName",
                                  return_value=(str(Path(directory) / "missing.h5"), "")), patch.object(
                    QMessageBox, "warning",
                ) as warning:
                    dialog.browse()
                    warning.assert_called_once()
                with patch.object(QFileDialog, "getOpenFileName", return_value=(str(archive.path), "")):
                    dialog.browse()
                self.assertEqual(dialog.volume.value(), 2)
                dialog.recorded.setChecked(False)
                dialog.intervals.setText("bad")
                dialog.calculate()
                self.assertIn("start,end", dialog.status.text())
                dialog.intervals.setText("3,4")
                with self.assertLogs("avantes_analysis_task", level="ERROR"):
                    dialog.calculate()
                    dialog.reject()
                    self.assertTrue(dialog.isVisible())
                    self.wait(lambda: dialog.worker is None)
                self.assertIn("No spectra", dialog.status.text())
                self.assertTrue(dialog.calculate_button.isEnabled())
                dialog.intervals.setText("0, 2")
                dialog.calculate()
                self.wait(lambda: dialog.worker is None)
                self.assertEqual(dialog.status.text(), "Calculation complete.")
            finally:
                dialog.close()

    def test_live_error_recovers_on_next_snapshot(self):
        with TemporaryDirectory() as directory:
            run = make_archive(Path(directory) / "fricke.h5")
            parent = QMainWindow()
            parent.analysis_worker = None
            parent.collection_point_index = 12
            parent.collection_run = run
            window = LiveMCRWindow(parent)
            try:
                window.set_run(run, {})
                window.show()
                with patch("avantes_data_window.read_live_snapshot", side_effect=OSError("locked")):
                    window.refresh()
                    self.assertEqual(window.summary.text(), "locked")
                with patch("avantes_data_window.fit_live_snapshot", side_effect=ValueError("could not fit")), self.assertLogs(
                    "avantes_analysis_task", level="ERROR",
                ):
                    window.refresh()
                    self.wait(lambda: window.worker is None)
                    self.assertIn("could not fit", window.summary.text())
                window.apply_options({"components": 1})
                self.wait(lambda: window.worker is None)
                self.assertIsNotNone(window.result)
                with h5py.File(run.path, "r") as file:
                    tail = file["entry/od_live/od"][-1]
                parent.collection_point_index = run.append(160, 1160, None, None, tail, tail, {})
                window.refresh()
                self.wait(lambda: window.worker is None)
                self.assertIn("held at the last reference", window.summary.text())
            finally:
                self.wait(lambda: window.worker is None)
                window.close()
                parent.close()

    def test_mcr_result_dashboard_switches_units_and_accepts_refit(self):
        with TemporaryDirectory() as directory:
            run = make_archive(Path(directory) / "fricke.h5")
            with h5py.File(run.path, "r+") as file:
                file["entry/irradiation/dose_rate_set"][()] = 60
                file["entry/acquisition/dose"][:] = file["entry/acquisition/time"][:] / 60
            run.recalculate()
            path = fit_mcr(run, 1)
            run.recalculate()
            result = read_mcr(run, path)
            self.assertTrue(result["stale"])
            self.assertIsNotNone(result["dose"])
            def click_refit():
                dialog = self.app.activeModalWidget()
                next(button for button in dialog.findChild(QDialogButtonBox).buttons() if "Refit" in button.text()).click()
            QTimer.singleShot(0, click_refit)
            self.assertTrue(show_mcr_dialog(None, result, allow_refit=True))
