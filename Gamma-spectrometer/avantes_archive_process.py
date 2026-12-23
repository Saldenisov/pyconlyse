"""Qt lifecycle and result transport for an independent archive fit."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PyQt5.QtCore import QProcess, QProcessEnvironment
from PyQt5.QtWidgets import QApplication


SOLVER = Path(__file__).with_name("avantes_archive_fit.py")


class ArchiveFitProcess(QProcess):
    """Run SK-Ana outside the acquisition process and load its result on completion."""

    def __init__(self, path, options, parent):
        super().__init__(parent)
        self.output = TemporaryDirectory(prefix="gamma-archive-fit-")
        self.result_path = Path(self.output.name) / "fit.npz"
        environment = QProcessEnvironment.systemEnvironment()
        for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
            environment.insert(name, "1")
        self.setProcessEnvironment(environment)
        self.setProgram(sys.executable)
        self.setArguments(["-E", "-s", str(SOLVER), str(path), str(self.result_path), json.dumps(options)])
        QApplication.instance().aboutToQuit.connect(self.stop)

    def result(self, exit_code, exit_status):
        try:
            if exit_code or exit_status != QProcess.NormalExit:
                details = bytes(self.readAllStandardError()).decode("utf-8", errors="replace").strip()
                raise ValueError(details or "Archive MCR-ALS process stopped before returning a result.")
            with np.load(self.result_path, allow_pickle=False) as data:
                result = {key: data[key].item() if data[key].ndim == 0 else data[key] for key in data.files}
            result.setdefault("anchor_dose", None)
            result.setdefault("dose", None)
            return result
        finally:
            self.output.cleanup()

    def cleanup(self):
        self.output.cleanup()

    def stop(self):
        if self.state() != QProcess.NotRunning:
            self.kill()
            self.waitForFinished()
        self.cleanup()
