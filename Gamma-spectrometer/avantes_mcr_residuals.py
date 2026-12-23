"""Reconstruction error plots shared by saved and live MCR-ALS results."""

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QSlider, QSplitter, QVBoxLayout, QWidget


class ReconstructionErrorPlots(QWidget):
    """Plot the signed spectral residual and the RMSE of each time point."""

    def __init__(self, *, with_selector=False):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.result = None
        self.time_in_minutes = True
        self.selector = None
        if with_selector:
            row = QHBoxLayout()
            self.point_label = QLabel()
            self.selector = QSlider(Qt.Horizontal)
            self.selector.setAccessibleName("Reconstruction time point")
            self.selector.valueChanged.connect(self.update_spectrum)
            row.addWidget(self.point_label)
            row.addWidget(self.selector)
            layout.addLayout(row)
        plots = QSplitter(Qt.Horizontal)
        plots.setChildrenCollapsible(False)
        self.spectral_plot = pg.PlotWidget(title="Spectral residual")
        self.spectral_plot.setObjectName("mcr_spectral_residual")
        self.spectral_plot.setLabel("bottom", "Wavelength", units="nm")
        self.spectral_plot.setLabel("left", "Residual (OD)")
        self.spectral_plot.addLine(y=0, pen=pg.mkPen("#727980", style=Qt.DashLine))
        self.spectral_curve = self.spectral_plot.plot(pen=pg.mkPen("#ffb86b", width=2), connect="finite")
        self.time_plot = pg.PlotWidget(title="Reconstruction RMSE")
        self.time_plot.setObjectName("mcr_reconstruction_rmse")
        self.time_plot.setLabel("left", "RMSE (OD)")
        self.time_curve = self.time_plot.plot(pen=pg.mkPen("#ffb86b", width=2), connect="finite")
        for plot in (self.spectral_plot, self.time_plot):
            plot.getAxis("bottom").enableAutoSIPrefix(False)
            plot.showGrid(x=True, y=True, alpha=0.25)
            plots.addWidget(plot)
        layout.addWidget(plots)

    def clear(self):
        self.result = None
        self.spectral_curve.setData([], [])
        self.time_curve.setData([], [])
        if self.selector is not None:
            self.point_label.clear()

    def set_result(self, result, *, time_in_minutes=True, index=0):
        self.result = result
        self.time_in_minutes = time_in_minutes
        if self.selector is not None:
            self.selector.blockSignals(True)
            self.selector.setRange(0, len(result["time"]) - 1)
            self.selector.setValue(index)
            self.selector.blockSignals(False)
        self.set_axis()
        self.update_spectrum(index)

    def set_axis(self, *, dose=False):
        result = self.result
        x = result["dose"] if dose else result["time"] / (60 if self.time_in_minutes else 1)
        units = "Gy" if dose else "min" if self.time_in_minutes else "s"
        self.time_plot.setLabel("bottom", "Accumulated dose" if dose else "Elapsed time", units=units)
        residual = result["residual"]
        finite = np.isfinite(residual)
        count = finite.sum(axis=1)
        squared = np.square(np.where(finite, residual, 0)).sum(axis=1)
        rmse = np.sqrt(np.divide(squared, count, out=np.full(len(residual), np.nan), where=count > 0))
        valid = np.isfinite(x)
        self.time_curve.setData(x[valid], rmse[valid])

    def update_spectrum(self, index):
        if self.result is None:
            return
        self.spectral_curve.setData(self.result["wavelength"], self.result["residual"][index])
        if self.selector is not None:
            self.point_label.setText(f"{self.result['time'][index]:.1f} s")
