"""Reusable two-dimensional OD map and its cursor-selected profiles."""

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import QRectF, Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QMainWindow, QPushButton, QSplitter, QVBoxLayout, QWidget


class ODHeatmapWindow(QMainWindow):
    """Floating OD time map window."""

    refresh_requested = pyqtSignal()
    closed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("OD Time Map")
        self.resize(1000, 700)

        self.wavelengths = None
        self.times = None
        self.heatmap = None
        self._regions_initialized = False
        self.detail_range = None
        self.follow_data = True

        central_widget = QWidget()
        central_layout = QVBoxLayout(central_widget)
        central_layout.setContentsMargins(0, 0, 0, 0)
        self.setCentralWidget(central_widget)

        controls = QHBoxLayout()
        self.od_source = QComboBox()
        for label, source in (
            ("Measured OD (as recorded)", "od_delta"),
            ("Recalculated OD from raw", "od_reprocessed"),
            ("OD vs initial blank", "od_vs_blank"),
            ("OD corrected for blank drift", "od_corrected"),
            ("Estimated blank drift", "blank_drift"),
            ("OD vs lamp reference", "od_raw"),
        ):
            self.od_source.addItem(label, source)
        self.od_source.currentIndexChanged.connect(self.refresh_requested)
        controls.addWidget(self.od_source)
        detail = QPushButton("Load Zoomed Time Range")
        detail.clicked.connect(self.load_detail)
        controls.addWidget(detail)
        overview = QPushButton("Overview")
        overview.clicked.connect(self.show_overview)
        controls.addWidget(overview)
        central_layout.addLayout(controls)

        self.plot = pg.PlotWidget(title="OD Time Map")
        self.plot.setLabel('left', 'Time', units='s')
        self.plot.setLabel('bottom', 'Wavelength', units='nm')
        self.plot.getAxis('left').enableAutoSIPrefix(False)
        self.plot.getAxis('bottom').enableAutoSIPrefix(False)
        self.plot.showGrid(x=True, y=True)

        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.image_item.setColorMap(pg.colormap.get("viridis"))
        self.plot.addItem(self.image_item)

        self.wavelength_region = pg.LinearRegionItem([350, 450], orientation='vertical')
        self.time_region = pg.LinearRegionItem([0, 1], orientation='horizontal')
        self.wavelength_region.setZValue(10)
        self.time_region.setZValue(11)
        self.wavelength_region.sigRegionChanged.connect(self.update_profiles)
        self.time_region.sigRegionChanged.connect(self.update_profiles)
        self.plot.addItem(self.wavelength_region)
        self.plot.addItem(self.time_region)
        self.plot.setYRange(0, 1, padding=0)
        self.plot.getViewBox().sigRangeChangedManually.connect(self.stop_following)
        self.vertical_splitter = QSplitter(Qt.Vertical)
        self.vertical_splitter.setChildrenCollapsible(False)
        self.vertical_splitter.addWidget(self.plot)

        self.profile_splitter = profile_splitter = QSplitter(Qt.Horizontal)
        profile_splitter.setChildrenCollapsible(False)
        self.kinetics_plot = pg.PlotWidget(title="Kinetics: mean OD over wavelength band")
        self.kinetics_plot.setLabel('left', 'OD', units='AU')
        self.kinetics_plot.setLabel('bottom', 'Time', units='s')
        self.kinetics_plot.getAxis('bottom').enableAutoSIPrefix(False)
        self.kinetics_plot.showGrid(x=True, y=True)
        self.kinetics_curve = self.kinetics_plot.plot(pen=pg.mkPen('y', width=2), symbol='o', symbolSize=4)
        profile_splitter.addWidget(self.kinetics_plot)

        self.spectrum_plot = pg.PlotWidget(title="Spectrum: mean OD over time band")
        self.spectrum_plot.setLabel('left', 'OD', units='AU')
        self.spectrum_plot.setLabel('bottom', 'Wavelength', units='nm')
        self.spectrum_plot.getAxis('bottom').enableAutoSIPrefix(False)
        self.spectrum_plot.showGrid(x=True, y=True)
        self.spectrum_curve = self.spectrum_plot.plot(pen=pg.mkPen('c', width=2))
        profile_splitter.addWidget(self.spectrum_plot)
        self.vertical_splitter.addWidget(profile_splitter)
        self.vertical_splitter.setStretchFactor(0, 1)
        self.vertical_splitter.setStretchFactor(1, 2)
        self.vertical_splitter.setSizes([220, 480])
        central_layout.addWidget(self.vertical_splitter, 1)

    def closeEvent(self, event):
        """Hide the window while retaining its cursor regions and viewport."""
        super().closeEvent(event)
        self.closed.emit()

    def stop_following(self, *args):
        self.follow_data = False

    def reset_view(self):
        self.detail_range = None
        self.follow_data = True
        self._regions_initialized = False

    def load_detail(self):
        """Read the visible time range at higher sampling density."""
        self.detail_range = tuple(self.plot.viewRange()[1])
        self.refresh_requested.emit()

    def show_overview(self):
        """Restore the full time and wavelength display without moving the cursors."""
        self.detail_range = None
        self.follow_data = True
        self.refresh_requested.emit()

    def set_heatmap(self, wavelengths, rows, times, total_points):
        """Render at most 500 measured rows and preserve exact data for cursor profiles."""
        self.wavelengths = wavelengths
        self.times = np.asarray(times, dtype=float)
        self.heatmap = np.array(rows, dtype=float) if len(rows) else None
        if self.heatmap is None:
            self.image_item.setVisible(False)
            self.kinetics_curve.setData([], [])
            self.spectrum_curve.setData([], [])
            self.plot.setTitle("OD Time Map (no points in range)")
            return

        x_edges = self._edges_from_centers(self.wavelengths)
        y_edges = self._time_edges(self.times)
        x_min, x_max = float(x_edges[0]), float(x_edges[-1])
        y_min, y_max = float(y_edges[0]), float(y_edges[-1])
        finite = np.isfinite(self.heatmap)
        self.image_item.setVisible(bool(finite.any()))
        if finite.any():
            # Rasterize by actual elapsed time. Empty bins show gaps such as a DC pause.
            height = min(500, len(self.times))
            width = min(1024, len(self.wavelengths))
            target_wl = x_min + (np.arange(width) + 0.5) * (x_max - x_min) / width
            edges = np.searchsorted(x_edges, target_wl, side="right") - 1
            time_bins = np.clip(((self.times - y_min) * height / (y_max - y_min)).astype(int),
                                0, height - 1)
            image = np.full((height, width), np.nan, dtype=np.float32)
            image[time_bins] = self.heatmap[:, edges]
            levels = np.min(self.heatmap[finite]), np.max(self.heatmap[finite])
            self.image_item.setImage(image, autoLevels=False, levels=levels)
            self.image_item.setRect(QRectF(x_min, y_min, x_max - x_min, y_max - y_min))
        note = "" if finite.any() else " | no valid OD"
        self.plot.setTitle(f"OD Time Map ({len(rows)} shown / {total_points} recorded{note})")
        if self.follow_data:
            self.plot.setXRange(x_min, x_max, padding=0)
            self.plot.setYRange(y_min, y_max, padding=0)
        self._initialize_regions(x_min, x_max, y_min, y_max)
        self.update_profiles()

    def _edges_from_centers(self, centers):
        """Build cell edges from monotonically increasing center coordinates."""
        centers = np.asarray(centers, dtype=float)
        if len(centers) == 1:
            return np.array([centers[0] - 0.5, centers[0] + 0.5])
        mids = (centers[:-1] + centers[1:]) / 2.0
        first = centers[0] - (mids[0] - centers[0])
        last = centers[-1] + (centers[-1] - mids[-1])
        return np.concatenate(([first], mids, [last]))

    def _time_edges(self, times):
        """Build time cell edges while keeping first edge at zero when possible."""
        times = np.asarray(times, dtype=float)
        if len(times) == 1:
            width = max(times[0], 1.0)
            return np.array([max(0.0, times[0] - width / 2.0), times[0] + width / 2.0])
        edges = self._edges_from_centers(times)
        edges[0] = max(0.0, edges[0])
        if edges[-1] <= edges[0]:
            edges[-1] = edges[0] + 1.0
        return edges

    def _initialize_regions(self, x_min, x_max, y_min, y_max):
        """Set initial cursor regions once."""
        if self._regions_initialized:
            return
        x_width = x_max - x_min
        y_width = y_max - y_min
        self.wavelength_region.setRegion([x_min + 0.4 * x_width, x_min + 0.6 * x_width])
        self.time_region.setRegion([y_min, max(y_min + min(y_width, 1.0), y_min + 0.1)])
        self._regions_initialized = True

    def update_profiles(self):
        """Update kinetics and spectrum from cursor-selected regions."""
        if self.heatmap is None or self.wavelengths is None or self.times is None:
            return

        wl_min, wl_max = self.wavelength_region.getRegion()
        time_min, time_max = self.time_region.getRegion()
        wl_mask = (self.wavelengths >= min(wl_min, wl_max)) & (self.wavelengths <= max(wl_min, wl_max))
        time_mask = (self.times >= min(time_min, time_max)) & (self.times <= max(time_min, time_max))

        if np.any(wl_mask):
            kinetics = self.mean_profile(self.heatmap[:, wl_mask], axis=1)
            if np.isfinite(kinetics).any():
                self.kinetics_curve.setData(self.times, kinetics)
            else:
                self.kinetics_curve.setData([], [])
            self.kinetics_plot.setTitle(
                f"Kinetics: mean OD {min(wl_min, wl_max):.1f}-{max(wl_min, wl_max):.1f} nm"
            )
        else:
            self.kinetics_curve.setData([], [])

        if np.any(time_mask):
            spectrum = self.mean_profile(self.heatmap[time_mask, :], axis=0)
            self.spectrum_curve.setData(self.wavelengths, spectrum)
            self.spectrum_plot.setTitle(
                f"Spectrum: mean OD {min(time_min, time_max):.1f}-{max(time_min, time_max):.1f} s"
            )
        else:
            self.spectrum_curve.setData([], [])

    @staticmethod
    def mean_profile(values, axis):
        counts = np.isfinite(values).sum(axis=axis)
        totals = np.nansum(values, axis=axis)
        return np.divide(totals, counts, out=np.full_like(totals, np.nan), where=counts > 0)
