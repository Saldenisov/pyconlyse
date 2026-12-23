"""Independent analysis windows for live acquisition and archived Gamma runs."""

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import QProcess, Qt, QTimer
from PyQt5.QtWidgets import (
    QCheckBox, QFileDialog, QLabel, QMainWindow, QMessageBox, QPushButton, QSplitter, QToolBar, QVBoxLayout, QWidget,
)

from avantes_analysis import read_mcr
from avantes_analysis_task import RunAnalysisThread
from avantes_archive_process import ArchiveFitProcess
from avantes_fricke_view import FrickeDoseRateDialog
from avantes_live_mcr import align_components, fit_live_snapshot, read_live_snapshot
from avantes_mcr_view import ask_mcr_options, show_mcr_dialog
from avantes_mcr_residuals import ReconstructionErrorPlots
from avantes_od_map import ODHeatmapWindow
from avantes_run import AvantesRun


ANALYSIS_ERRORS = (OSError, ValueError, KeyError, RuntimeError, TypeError)
LIVE_REFRESH_MS = 3000


def archive_contains(viewer, path):
    """An open archive must be closed before that file is attached to acquisition."""
    return any(path.samefile(window.run.path) for window in viewer.findChildren(ArchiveWindow)
               if window.run.path.exists())


def open_archive(viewer):
    """Inspect a separate file without changing the run attached to the viewer."""
    filename, _ = QFileDialog.getOpenFileName(
        viewer, "Open HDF5 for Analysis", viewer.save_folder_input.text(), "Avantes HDF5 (*.h5 *.hdf5)",
    )
    if not filename:
        return
    try:
        run = AvantesRun(filename)
        for current in (viewer.collection_run, viewer.preparation_run):
            if current is not None and current.path.exists() and run.path.samefile(current.path):
                raise ValueError("This file is attached to acquisition. Use Show DC or Live MCR-ALS for it.")
        for window in viewer.findChildren(ArchiveWindow):
            if window.run.path.exists() and run.path.samefile(window.run.path):
                window.show()
                window.raise_()
                return
        window = ArchiveWindow(viewer, run)
        window.show()
    except ANALYSIS_ERRORS as exc:
        QMessageBox.warning(viewer, "Open HDF5 for Analysis", str(exc))


def show_live_mcr(viewer):
    """Reuse the live fit window for the same acquisition."""
    run = viewer.collection_run
    if run is None:
        return
    window = viewer.live_mcr_window
    if window is None:
        window = viewer.live_mcr_window = LiveMCRWindow(viewer)
    window.set_run(run, viewer.mcr_options)
    window.show()
    window.raise_()
    window.refresh()


class ArchiveWindow(ODHeatmapWindow):
    """An archive has its own plots and read-only analysis actions."""

    def __init__(self, parent, run):
        _, _, _, self.total_rows = run.info()
        if not self.total_rows:
            raise ValueError("The selected HDF5 file has no recorded sample spectra.")
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.run = run
        self.options = {}
        self.worker = None
        self.fricke_dialog = None
        self.setWindowTitle(f"Archive Analysis - {run.path.name}")
        toolbar = QToolBar("Archive analysis", self)
        toolbar.setMovable(False)
        toolbar.addAction("Calculate dose rate…", self.show_fricke)
        self.mcr_action = toolbar.addAction("Run MCR-ALS…", self.run_mcr)
        self.saved_mcr = toolbar.addAction("Show saved MCR-ALS", self.show_saved_mcr)
        self.addToolBar(toolbar)
        self.refresh_requested.connect(self.render)
        self.render()

    def render(self):
        try:
            wavelengths, rows, times = self.run.view(self.od_source.currentData(), self.detail_range)
            self.set_heatmap(wavelengths, rows, times, self.total_rows)
        except ANALYSIS_ERRORS as exc:
            self.statusBar().showMessage(str(exc))

    def show_fricke(self):
        if self.fricke_dialog is not None:
            self.fricke_dialog.raise_()
            return
        dialog = FrickeDoseRateDialog(self, str(self.run.path.parent), RunAnalysisThread)
        try:
            dialog.load_file(self.run.path)
        except ANALYSIS_ERRORS as exc:
            dialog.deleteLater()
            QMessageBox.warning(self, "Calculate dose rate", str(exc))
            return
        dialog.browse_button.hide()
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(self.clear_fricke_dialog)
        self.fricke_dialog = dialog
        dialog.show()

    def clear_fricke_dialog(self):
        self.fricke_dialog = None

    def run_mcr(self):
        if not self.mcr_action.isEnabled():
            return
        self.mcr_action.setEnabled(False)
        dialog = ask_mcr_options(self, self.options, on_accept=self.start_fit)
        dialog.rejected.connect(lambda: self.mcr_action.setEnabled(True))

    def start_fit(self, options):
        self.options = options
        self.worker = ArchiveFitProcess(self.run.path, options, self)
        self.worker.finished.connect(self.show_fit)
        self.worker.errorOccurred.connect(self.fit_process_error)
        self.mcr_action.setEnabled(False)
        self.statusBar().showMessage("Fitting archive spectra…")
        self.worker.start()

    def release_fit(self):
        worker = self.worker
        self.worker = None
        self.mcr_action.setEnabled(True)
        worker.deleteLater()
        return worker

    def fit_process_error(self, error):
        if error == QProcess.FailedToStart:
            worker = self.release_fit()
            worker.cleanup()
            self.statusBar().showMessage(f"Could not start archive MCR-ALS: {worker.errorString()}")

    def show_fit(self, exit_code, exit_status):
        worker = self.release_fit()
        try:
            result = worker.result(exit_code, exit_status)
        except ANALYSIS_ERRORS as exc:
            self.statusBar().showMessage(str(exc))
            return
        self.statusBar().showMessage("Archive fit complete.")
        show_mcr_dialog(self, result, allow_refit=False, modeless=True)

    def show_saved_mcr(self):
        try:
            result = read_mcr(self.run)
            if result is None:
                self.statusBar().showMessage("No MCR-ALS fit is saved in this file.")
                return
            show_mcr_dialog(self, result, allow_refit=False, modeless=True)
        except ANALYSIS_ERRORS as exc:
            self.statusBar().showMessage(str(exc))

    def closeEvent(self, event):
        if self.worker is not None or (self.fricke_dialog is not None and self.fricke_dialog.worker is not None):
            self.statusBar().showMessage("Wait for the current calculation to finish before closing.")
            event.ignore()
            return
        super().closeEvent(event)


class LiveMCRWindow(QMainWindow):
    """Fit snapshots periodically, with at most one fit in flight per window."""

    def __init__(self, parent):
        super().__init__(parent)
        self.resize(850, 650)
        self.run = None
        self.options = {}
        self.worker = None
        self.result = None
        self.last_signature = None
        self.generation = 0
        self.curves = []
        self.timer = QTimer(self, interval=LIVE_REFRESH_MS)
        self.timer.timeout.connect(self.refresh)

        body = QWidget()
        layout = QVBoxLayout(body)
        self.summary = QLabel("Waiting for spectra…")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.settings = QPushButton("Fit settings…")
        self.settings.clicked.connect(self.configure)
        layout.addWidget(self.settings)
        self.show_errors = QCheckBox("Show reconstruction error")
        self.show_errors.setEnabled(False)
        layout.addWidget(self.show_errors)
        plots = QSplitter(Qt.Vertical)
        plots.setChildrenCollapsible(False)
        self.spectra = pg.PlotWidget(title="Live component spectra")
        self.spectra.setLabel("bottom", "Wavelength", units="nm")
        self.spectra.setLabel("left", "OD at peak amplitude")
        self.kinetics = pg.PlotWidget(title="Live component kinetics")
        self.kinetics.setLabel("bottom", "Elapsed time", units="s")
        self.kinetics.setLabel("left", "L2 amplitude (OD)")
        for plot in (self.spectra, self.kinetics):
            plot.getAxis("bottom").enableAutoSIPrefix(False)
            plots.addWidget(plot)
        layout.addWidget(plots, 1)
        self.reconstruction_errors = ReconstructionErrorPlots(with_selector=True)
        self.reconstruction_errors.hide()
        self.show_errors.toggled.connect(self.reconstruction_errors.setVisible)
        layout.addWidget(self.reconstruction_errors, 1)
        self.setCentralWidget(body)

    def set_run(self, run, options):
        if self.run is not None and self.run.path == run.path:
            return
        self.run = run
        self.setWindowTitle(f"Live MCR-ALS - {run.path.name}")
        self.options = dict(options or {"components": 1, "subtract_first": True})
        self.reset_fit()

    def reset_fit(self):
        self.generation += 1
        self.last_signature = None
        self.result = None
        self.spectra.clear()
        self.kinetics.clear()
        self.curves.clear()
        self.reconstruction_errors.clear()
        self.reconstruction_errors.hide()
        self.show_errors.setEnabled(False)
        self.summary.setText("Waiting for spectra…")

    def configure(self):
        self.settings.setEnabled(False)
        dialog = ask_mcr_options(self, self.options, live=True, on_accept=self.apply_options)
        dialog.finished.connect(lambda: self.settings.setEnabled(True))

    def apply_options(self, options):
        self.options = options
        self.reset_fit()
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if self.worker is not None or not self.isVisible() or self.run is None:
            return
        viewer = self.parent()
        if viewer.analysis_worker is not None:
            return
        current = viewer.collection_run
        if current is None or current.path != self.run.path:
            self.timer.stop()
            self.summary.setText("This run is no longer attached to acquisition.")
            return
        try:
            stat = self.run.path.stat()
            signature = (stat.st_mtime_ns, stat.st_size, viewer.collection_point_index)
            if signature == self.last_signature:
                return
            snapshot = read_live_snapshot(self.run)
        except ANALYSIS_ERRORS as exc:
            self.summary.setText(str(exc))
            return
        self.last_signature = signature
        options = self.options.copy()
        if np.count_nonzero(np.isfinite(snapshot.od).any(axis=1)) <= options["components"]:
            self.summary.setText(f"Waiting for at least {options['components'] + 1} valid spectra.")
            return
        self.worker = RunAnalysisThread(lambda: fit_live_snapshot(snapshot, **options))
        self.worker.snapshot = snapshot
        self.worker.generation = self.generation
        self.worker.finished.connect(self.show_fit)
        self.summary.setText("Updating live fit…")
        self.worker.start()

    def show_fit(self):
        worker = self.worker
        self.worker = None
        worker.deleteLater()
        current = self.parent().collection_run
        if current is None or current.path != self.run.path:
            return
        if worker.generation != self.generation:
            # Settings changed while this job was running. Coalesce edits into
            # one fresh snapshot without waiting for the next polling tick.
            self.refresh()
            return
        if worker.error:
            self.summary.setText(worker.error)
            return
        signed = self.options.get("signed_spectra", False) and self.options.get("signed_amplitudes", False)
        self.result = align_components(self.result, worker.result, signed=signed)
        elapsed = self.result["time"]
        wavelength = self.result["wavelength"]
        errors = self.reconstruction_errors
        current_index = errors.selector.value()
        at_latest = errors.result is None or current_index == errors.selector.maximum()
        index = (len(elapsed) - 1 if at_latest else
                 int(np.argmin(np.abs(elapsed - errors.result["time"][current_index]))))
        errors.set_result(self.result, time_in_minutes=False, index=index)
        self.show_errors.setEnabled(True)
        errors.setVisible(self.show_errors.isChecked())
        for index, (spectrum, amplitude) in enumerate(zip(self.result["spectra"], self.result["amplitudes"].T)):
            if index == len(self.curves):
                pen = pg.mkPen(pg.intColor(index, hues=3), width=2)
                self.curves.append((self.spectra.plot(pen=pen), self.kinetics.plot(pen=pen)))
            spectral_curve, kinetic_curve = self.curves[index]
            spectral_curve.setData(wavelength, spectrum * np.max(np.abs(amplitude)))
            kinetic_curve.setData(elapsed, amplitude)
        snapshot = worker.snapshot
        if snapshot.reference_count < 2:
            drift = "No repeated reference; drift is not removed."
        elif elapsed[-1] > snapshot.latest_reference:
            drift = "Drift is held at the last reference for newer points."
        else:
            drift = "Corrected using measured references."
        status = "Converged" if self.result["converged"] else "Iteration limit reached"
        self.summary.setText(f"Provisional fit | {len(elapsed)} spectra | Last point {elapsed[-1]:.1f} s | "
                             f"RMSE {self.result['rmse']:.3g} OD | {status}. {drift}")
