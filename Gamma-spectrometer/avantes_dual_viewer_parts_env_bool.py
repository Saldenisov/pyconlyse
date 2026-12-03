"""Implementation for _env_bool and related operations."""

from avantes_parallel import parallel_full_measurement


def _bind_avantes_dual_viewer_parts_env_bool(api):
    """Bind implementation to the owning module and its runtime state."""

    def _env_bool(name: str, default: bool = False) -> bool:
        value = api.os.environ.get(name)
        if value is None:
            return default
        return value.strip().lower() not in {"0", "false", "no", "off"}

    _env_bool.__module__ = api.__name__
    _env_bool.__qualname__ = "_env_bool"

    class WavelengthTrackerWindow(api.QMainWindow):
        """Window for tracking OD at a specific wavelength over time."""

        def __init__(self, parent, wavelength):
            super().__init__(parent)
            self.parent_viewer = parent
            self.target_wavelength = wavelength
            self.od_history = []
            self.time_history = []
            self.start_time = api.time.time()  # Track time from window creation

            self.init_ui()

        def init_ui(self):
            """Initialize the tracker window UI."""
            self.setWindowTitle(f"OD Tracking at {self.target_wavelength:.1f} nm")
            self.setGeometry(150, 150, 800, 400)

            central_widget = api.QWidget()
            self.setCentralWidget(central_widget)
            layout = api.QVBoxLayout(central_widget)

            # Current value display
            value_group = api.QGroupBox("Current Value")
            value_layout = api.QHBoxLayout()

            value_layout.addWidget(api.QLabel(f"Wavelength: {self.target_wavelength:.1f} nm"))
            value_layout.addStretch()

            value_layout.addWidget(api.QLabel("OD:"))
            self.od_value_label = api.QLabel("---")
            font = api.QFont()
            font.setPointSize(16)
            font.setBold(True)
            self.od_value_label.setFont(font)
            value_layout.addWidget(self.od_value_label)

            value_group.setLayout(value_layout)
            layout.addWidget(value_group)

            # Time series plot
            self.plot = api.pg.PlotWidget(title=f"OD Time Series at {self.target_wavelength:.1f} nm")
            self.plot.setLabel('left', 'OD (Absorbance)', units='AU')
            self.plot.setLabel('bottom', 'Time', units='s')
            self.plot.showGrid(x=True, y=True)
            self.curve = self.plot.plot(pen=api.pg.mkPen('g', width=2), symbol='o', symbolSize=5)
            layout.addWidget(self.plot, stretch=1)

            # Control buttons
            btn_layout = api.QHBoxLayout()

            self.clear_btn = api.QPushButton("Clear History")
            self.clear_btn.clicked.connect(self.clear_history)
            btn_layout.addWidget(self.clear_btn)

            btn_layout.addStretch()

            self.export_btn = api.QPushButton("Export Time Series")
            self.export_btn.clicked.connect(self.export_time_series)
            btn_layout.addWidget(self.export_btn)

            layout.addLayout(btn_layout)

        def set_wavelength(self, wavelength):
            """Update tracked wavelength."""
            self.target_wavelength = wavelength
            self.setWindowTitle(f"OD Tracking at {wavelength:.1f} nm")
            self.plot.setTitle(f"OD Time Series at {wavelength:.1f} nm")
            # Don't clear history when changing wavelength, just reset time
            self.start_time = api.time.time()
            self.clear_history()

        def update_od_value(self, od_spectrum, wavelengths):
            """Update OD value and time series."""
            # Find closest wavelength index
            idx = api.np.argmin(api.np.abs(wavelengths - self.target_wavelength))
            od_value = od_spectrum[idx]

            # Update current value display
            self.od_value_label.setText(f"{od_value:.4f}")

            # Calculate elapsed time from tracker window start
            elapsed_time = api.time.time() - self.start_time

            # Add to history
            self.time_history.append(elapsed_time)
            self.od_history.append(od_value)

            # Update plot
            self.curve.setData(self.time_history, self.od_history)

        def clear_history(self):
            """Clear time series history and reset start time."""
            self.od_history = []
            self.time_history = []
            self.start_time = api.time.time()  # Reset start time
            self.curve.setData([], [])
            self.od_value_label.setText("---")

        def export_time_series(self):
            """Export time series data to CSV."""
            if len(self.time_history) == 0:
                api.QMessageBox.warning(self, "No Data", "No time series data to export")
                return

            filename, _ = api.QFileDialog.getSaveFileName(
                self,
                "Export Time Series",
                f"od_timeseries_{self.target_wavelength:.0f}nm.csv",
                "CSV Files (*.csv)"
            )

            if filename:
                try:
                    data = api.np.column_stack((self.time_history, self.od_history))
                    api.np.savetxt(
                        filename,
                        data,
                        delimiter=',',
                        header=f'Time(s),OD@{self.target_wavelength:.1f}nm(AU)',
                        comments=''
                    )
                    api.QMessageBox.information(self, "Export Complete", f"Time series exported to {filename}")
                except Exception as e:
                    api.QMessageBox.critical(self, "Export Error", f"Failed to export:\n{str(e)}")

    WavelengthTrackerWindow.__module__ = api.__name__
    WavelengthTrackerWindow.__qualname__ = "WavelengthTrackerWindow"

    class CollectionSettingsDialog(api.QDialog):
        """Dialog for Arduino frequency and lamp-management settings."""

        def __init__(self, parent):
            super().__init__(parent)
            self.parent_viewer = parent
            self.setWindowTitle("Collection Settings")

            layout = api.QVBoxLayout(self)
            form = api.QFormLayout()

            self.frequency_spin = api.QSpinBox()
            self.frequency_spin.setRange(1, 100)
            self.frequency_spin.setValue(int(round(parent.arduino_frequency_hz)))
            form.addRow("Arduino frequency (Hz):", self.frequency_spin)

            self.warmup_spin = api.QDoubleSpinBox()
            self.warmup_spin.setRange(0.0, 3600.0)
            self.warmup_spin.setDecimals(1)
            self.warmup_spin.setSingleStep(10.0)
            self.warmup_spin.setValue(parent.lamp_warmup_seconds)
            form.addRow("Lamp warmup lead (s):", self.warmup_spin)

            self.min_off_spin = api.QDoubleSpinBox()
            self.min_off_spin.setRange(0.0, 3600.0)
            self.min_off_spin.setDecimals(1)
            self.min_off_spin.setSingleStep(10.0)
            self.min_off_spin.setValue(parent.lamp_min_off_seconds)
            form.addRow("Minimum lamp-off gap (s):", self.min_off_spin)

            self.auto_lamp_check = api.QCheckBox("Auto-control lamp during data collection")
            self.auto_lamp_check.setChecked(parent.auto_lamp_management_enabled)
            form.addRow("", self.auto_lamp_check)

            self.lamp_off_between_check = api.QCheckBox("Turn lamp off between long-interval points")
            self.lamp_off_between_check.setChecked(parent.lamp_off_between_points_enabled)
            form.addRow("", self.lamp_off_between_check)

            layout.addLayout(form)

            buttons = api.QDialogButtonBox(api.QDialogButtonBox.Ok | api.QDialogButtonBox.Cancel)
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)

    CollectionSettingsDialog.__module__ = api.__name__
    CollectionSettingsDialog.__qualname__ = "CollectionSettingsDialog"

    class MeasurementThread(api.QThread):
        """Background thread for parallel spectrometer measurements."""

        measurement_complete = api.pyqtSignal(dict)  # Signal with results
        measurement_error = api.pyqtSignal(str)  # Signal with error message

        def __init__(self, spectrometers, configs, num_measurements=1, timeout=10.0):
            super().__init__()
            self.spectrometers = spectrometers
            self.configs = configs
            self.num_measurements = num_measurements
            self.timeout = timeout
            self.diagnostics = {}

        def run(self):
            """Execute parallel measurement in background thread."""
            try:
                data_results = parallel_full_measurement(
                    self.spectrometers, self.configs, self.num_measurements,
                    timeout=self.timeout,
                    diagnostics=self.diagnostics,
                )
                if not any(success for success, _ in data_results.values()):
                    failures = [f"Ch{index + 1} {info['stage']}: {info['error']}"
                                for index, info in sorted(self.diagnostics.items()) if "error" in info]
                    self.measurement_error.emit("No spectra received. " + " | ".join(failures))
                    return
                self.measurement_complete.emit(data_results)

            except Exception as exc:
                self.measurement_error.emit(f"Measurement error: {exc}")

    MeasurementThread.__module__ = api.__name__
    MeasurementThread.__qualname__ = "MeasurementThread"

    return {
        "_env_bool": _env_bool,
        "WavelengthTrackerWindow": WavelengthTrackerWindow,
        "CollectionSettingsDialog": CollectionSettingsDialog,
        "MeasurementThread": MeasurementThread,
    }
