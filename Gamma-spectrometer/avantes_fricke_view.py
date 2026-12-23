"""Fricke dose rate dialog for the Gamma Analysis menu."""

import math

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from avantes_fricke import GY_PER_OD_AT_10_MM, calculate_dose_rate, exposure_clock, read_fricke_run


def parse_source_intervals(text):
    try:
        return tuple(tuple(float(value) * 60 for value in interval.split(","))
                     for interval in text.split(";") if interval.strip())
    except ValueError as exc:
        raise ValueError("Enter start,end pairs in minutes, separated by semicolons. Use a decimal point.") from exc


class FrickeDoseRateDialog(QDialog):
    def __init__(self, parent, folder, worker_class):
        super().__init__(parent)
        self.setWindowTitle("Calculate dose rate")
        self.setMinimumWidth(610)
        self.folder = folder
        self.worker_class = worker_class
        self.worker = None
        self.run = None

        layout = QVBoxLayout(self)
        file_row = QHBoxLayout()
        self.filename = QLineEdit()
        self.filename.setReadOnly(True)
        self.filename.setPlaceholderText("Select a Fricke measurement (.h5 or .hdf5)")
        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self.browse)
        file_row.addWidget(self.filename, 1)
        file_row.addWidget(self.browse_button)
        layout.addLayout(file_row)
        self.file_info = QLabel()
        self.file_info.setTextFormat(Qt.PlainText)
        self.file_info.setWordWrap(True)
        layout.addWidget(self.file_info)

        self.settings = QWidget()
        form = QFormLayout(self.settings)
        self.volume = self.add_input(form, "Filled sample volume (mL)")
        self.diameter = self.add_input(form, "Window diameter (mm)")
        self.path = self.add_input(form, "Optical path (mm)")
        self.depth = self.add_input(form, "Irradiated depth behind window (mm)")
        self.conversion = self.add_input(form, "304 nm dose conversion for 10 mm (Gy/OD)", GY_PER_OD_AT_10_MM)
        self.recorded = QCheckBox("Use recorded irradiation markers")
        self.recorded.toggled.connect(lambda checked: self.intervals.setReadOnly(checked))
        form.addRow(self.recorded)
        self.intervals = QLineEdit()
        self.intervals.setPlaceholderText("Example: 0, 4.5; 6, 12")
        self.intervals.setToolTip("Enter start,end pairs in minutes from the HDF5 run start. Separate pairs with semicolons.")
        form.addRow("Source-on intervals (elapsed min)", self.intervals)
        self.baseline = QCheckBox("Subtract 790–810 nm baseline from sample and reference spectra")
        self.baseline.setChecked(True)
        form.addRow(self.baseline)
        self.hold_reference = QCheckBox("Use the last reference for any later spectra")
        self.hold_reference.setToolTip("Assume optical drift stays constant after the last saved reference.")
        form.addRow(self.hold_reference)
        self.settings.setEnabled(False)
        layout.addWidget(self.settings)

        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        self.calculate_button = buttons.addButton("Calculate", QDialogButtonBox.ActionRole)
        self.calculate_button.setEnabled(False)
        self.calculate_button.clicked.connect(self.calculate)
        layout.addWidget(buttons)

    @staticmethod
    def add_input(form, label, default=0):
        spin = QDoubleSpinBox()
        spin.setDecimals(4)
        spin.setRange(0, 1e6)
        spin.setSpecialValueText("Required")
        spin.setValue(default)
        form.addRow(label, spin)
        return spin

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Fricke HDF5", self.folder, "HDF5 (*.h5 *.hdf5)")
        if not path:
            return
        try:
            self.load_file(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Open Fricke HDF5", str(exc))

    def load_file(self, path):
        run = read_fricke_run(path)
        self.run = run
        self.folder = str(run.path.parent)
        self.filename.setText(str(run.path))
        summary = (f"{run.sample_name or run.path.stem} | {len(run.times_s)} spectra | "
                   f"{len(run.reference_times_s)} references | Last spectrum: {run.times_s[-1] / 60:.3f} min")
        if run.reference_times_s[-1] < run.times_s[-1]:
            summary += (f"\nLast reference: {run.reference_times_s[-1] / 60:.3f} min. "
                        "Later spectra are excluded unless you choose to use the last reference for them.")
        self.file_info.setText(summary)
        timing_message = run.timing_issue
        if run.recorded_intervals_s:
            _, reference_states = exposure_clock(run.reference_times_s[1:], run.recorded_intervals_s)
            if (reference_states >= 0).any():
                timing_message = ("The recorded markers show irradiation on during a repeated reference. "
                                  "Review the source-on intervals before calculating.")
        self.status.setText(timing_message)
        self.hold_reference.setChecked(False)
        self.hold_reference.setEnabled(bool(run.reference_times_s[-1] < run.times_s[-1]))
        for field, value in ((self.volume, run.volume_ml), (self.diameter, run.diameter_mm),
                             (self.path, run.path_mm), (self.depth, run.path_mm)):
            field.setValue(value if math.isfinite(value) and value > 0 else 0)
        self.recorded.setEnabled(bool(run.recorded_intervals_s))
        self.recorded.setChecked(bool(run.recorded_intervals_s))
        self.intervals.setReadOnly(self.recorded.isChecked())
        self.intervals.setText("; ".join(f"{start / 60:.6f}, {stop / 60:.6f}"
                                         for start, stop in run.recorded_intervals_s))
        self.settings.setEnabled(True)
        self.calculate_button.setEnabled(True)

    def calculate(self):
        run = self.run
        if run is None or self.worker is not None:
            return
        try:
            intervals = (run.recorded_intervals_s if self.recorded.isChecked()
                         else parse_source_intervals(self.intervals.text()))
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        settings = dict(volume_ml=self.volume.value(), diameter_mm=self.diameter.value(),
                        path_mm=self.path.value(), irradiated_depth_mm=self.depth.value(), intervals_s=intervals,
                        gy_per_od_at_10_mm=self.conversion.value(), baseline=self.baseline.isChecked(),
                        hold_last_reference=self.hold_reference.isChecked())
        self.worker = self.worker_class(lambda: calculate_dose_rate(run, **settings))
        self.worker.finished.connect(self.on_calculated)
        self.settings.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.calculate_button.setEnabled(False)
        self.status.setText("Calculating dose rates…")
        self.worker.start()

    def on_calculated(self):
        worker = self.worker
        self.worker = None
        self.settings.setEnabled(True)
        self.browse_button.setEnabled(True)
        self.calculate_button.setEnabled(True)
        worker.deleteLater()
        self.status.setText(worker.error or "Calculation complete.")
        if worker.error is None:
            show_fricke_result(self, worker.result, self.volume.value(), modeless=not self.isModal())

    def reject(self):
        if self.worker is None:
            super().reject()


def show_fricke_result(parent, result, volume_ml, *, modeless=False):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Fricke dose rate results")
    dialog.resize(790, 580)
    layout = QVBoxLayout(dialog)
    form = QFormLayout()
    layout.addLayout(form)
    for label, text in (
        ("Mean dose rate in the filled sample", f"{result.mcr.mean_gy_min:.4g} Gy/min"),
        ("Estimated dose rate behind the window", f"{result.mcr.window_gy_min:.4g} Gy/min"),
        ("Direct 304 nm check (mean / window)", f"{result.direct.mean_gy_min:.4g} / {result.direct.window_gy_min:.4g} Gy/min"),
        ("Filled volume / window volume", f"{volume_ml:.4g} / {result.window_volume_ml:.4g} mL ({result.geometry_factor:.4g}×)"),
        ("Dose conversion at the optical path", f"{result.gy_per_od:.4g} Gy/OD"),
        ("Fit", f"One-component MCR, 280–360 nm | {len(result.exposure_min)} spectra | RMSE {result.mcr_rmse_od:.3g} OD"),
    ):
        value = QLabel(text)
        value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow(label, value)
    note = QLabel("The window estimate assumes a representative mixed sample and that all absorbed energy "
                  "was deposited in the cylinder behind the aperture. Dose deposited outside that volume "
                  "would lower the inferred window rate.")
    note.setWordWrap(True)
    layout.addWidget(note)
    if min(result.mcr.mean_gy_min, result.direct.mean_gy_min) <= 0:
        layout.addWidget(QLabel("A fitted slope is nonpositive. Check the 304 nm signal and irradiation intervals."))
    plot = pg.PlotWidget()
    plot.setLabel("bottom", "Accumulated source-on time (min)")
    plot.setLabel("left", "Corrected OD at 304 nm")
    plot.addLegend()
    plot.plot(result.exposure_min, result.corrected_od, pen=None, symbol="o", symbolSize=5,
              symbolBrush="#5ba8ce", symbolPen=None, name="Measured")
    plot.plot(result.exposure_min, result.mcr_od, pen=None, symbol="x", symbolSize=6,
              symbolPen="#f7b667", name="MCR reconstruction")
    for index, segment in enumerate(np.unique(result.segments)):
        rows = result.segments == segment
        plot.plot(result.exposure_min[rows], result.mcr.fitted_od[rows], pen=pg.mkPen("#f7b667", width=2),
                  name="Shared-slope fit" if index == 0 else None)
    layout.addWidget(plot, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if modeless:
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()
    else:
        dialog.exec_()
