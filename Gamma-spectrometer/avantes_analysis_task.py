"""Run numerical analysis without blocking the acquisition event loop."""

import logging

from PyQt5.QtCore import QThread
from PyQt5.QtWidgets import QApplication


class RunAnalysisThread(QThread):
    """Pass an operation's result or error back to its owning window."""

    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.result = None
        self.error = None
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.wait)

    def run(self):
        try:
            self.result = self.operation()
        except Exception as exc:
            logging.getLogger(__name__).exception("Run analysis failed")
            self.error = str(exc) or type(exc).__name__
