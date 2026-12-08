"""Menus for acquisition, live plots and separate archive analysis."""

def create_menu_bar(self):
    """Create top-level application menus."""
    data_menu = self.menuBar().addMenu("Data")
    data_menu.addAction("Open HDF5 for Analysis…", self.open_archive)
    self.resume_hdf5_action = data_menu.addAction("Open HDF5 to Resume…", self.load_collection_hdf5)
    data_menu.addAction("Load DAT...", self.load_collection_dat)

    analysis = self.menuBar().addMenu("Analysis")
    self.calibration_history_action = analysis.addAction("Calibration from raw data…", self.inspect_calibration_history)
    self.recalculate_action = analysis.addAction("Recalculate OD from blanks", self.recalculate_blank_od)
    self.live_mcr_action = analysis.addAction("Live MCR-ALS…", self.show_live_mcr)
    self.mcr_action = analysis.addAction("Run MCR-ALS…", self.run_mcr)
    self.show_mcr_action = analysis.addAction("Show latest MCR-ALS", self.show_latest_mcr)
    self.fricke_action = analysis.addAction("Calculate dose rate…", self.calculate_fricke_dose_rate)
    for action in (self.recalculate_action, self.mcr_action, self.show_mcr_action):
        action.setEnabled(False)

    experiment = self.menuBar().addMenu("Experiment")
    self.geometry_action = experiment.addAction("Dose and sample geometry…", self.edit_exposure_setup)
    self.irradiation_action = experiment.addAction("Mark irradiation on", self.toggle_irradiation_marker)
    self.irradiation_action.setEnabled(False)

    settings_menu = self.menuBar().addMenu("Settings")
    self.populate_settings_menu(settings_menu)

def populate_settings_menu(self, menu):
    """Populate settings actions."""
    menu.addAction("Spectrometer Settings…", self.open_spectrometer_settings)
    menu.addAction("Collection Settings...", self.open_collection_settings)
    menu.addSeparator()
    menu.addAction("Load JSON...", self.load_settings_json)
    menu.addAction("Save JSON As...", self.save_settings_json_as)
    menu.addAction("Update JSON", self.update_settings_json)


def open_spectrometer_settings(self):
    """Show the existing detector controls without resizing the main plots."""
    window = self.spectrometer_settings_window
    window.show()
    window.raise_()
    window.activateWindow()
