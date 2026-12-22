"""Desktop status, log and indicator widgets."""

from datetime import datetime

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QLabel, QTextEdit

from main_app.core.async_manager import ConnectionStatus


class ThreadSafeSignals(QObject):
    """Thread-safe signals for GUI updates."""

    # Signal for log messages: (level, message, timestamp)
    log_message = pyqtSignal(str, str, float)

    # Signal for status updates: (component, status_str, message)
    status_update = pyqtSignal(str, str, str)


class StatusIndicator(QLabel):
    """Visual status indicator widget."""

    _COLORS = {
        ConnectionStatus.CONNECTED: "#4CAF50",
        ConnectionStatus.RUNNING: "#2196F3",
        ConnectionStatus.STARTING: "#FF9800",
        ConnectionStatus.CONNECTING: "#FF9800",
        ConnectionStatus.STOPPING: "#9E9E9E",
        ConnectionStatus.STOPPED: "#757575",
        ConnectionStatus.ERROR: "#F44336",
    }

    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.setFixedSize(150, 30)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(
            """
            QLabel {
                border: 2px solid #ccc;
                border-radius: 5px;
                font-weight: bold;
                font-size: 11px;
            }
        """
        )
        self.set_status(ConnectionStatus.DISCONNECTED)

    def set_status(self, status: ConnectionStatus):
        """Update the visual status."""
        color = self._COLORS.get(status, "#E0E0E0")
        text_color = "white" if status in self._COLORS else "black"
        text = status.name if status in self._COLORS else "DISCONNECTED"

        self.setStyleSheet(
            f"""
            QLabel {{
                background-color: {color};
                color: {text_color};
                border: 2px solid #ccc;
                border-radius: 5px;
                font-weight: bold;
                font-size: 11px;
            }}
        """
        )
        self.setText(f"{self.name.title()}\n{text}")


class LedIndicator(QLabel):
    """Small circular LED indicator for on/off states."""

    def __init__(self, diameter: int = 14):
        super().__init__()
        self._diameter = diameter
        self.setFixedSize(diameter + 4, diameter + 4)
        self.set_off()

    def _set_color(self, color: str):
        d = self._diameter
        self.setStyleSheet(
            f"""
            QLabel {{
                background-color: {color};
                border-radius: {d // 2 + 2}px;
                border: 1px solid #444;
            }}
        """
        )
        self.setText("")

    def set_on(self):
        self._set_color("#2ECC71")  # green

    def set_off(self):
        self._set_color("#CCCCCC")  # grey

    def set_error(self):
        self._set_color("#E74C3C")  # red


class LogViewer(QTextEdit):
    """Log viewer widget with auto-scroll."""

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.max_lines = 1000
        self.line_count = 0

        # Setup font
        font = QFont("Consolas", 9)
        if not font.exactMatch():
            font = QFont("Courier New", 9)
        self.setFont(font)

        # Setup colors
        self.setStyleSheet(
            """
            QTextEdit {
                background-color: #1E1E1E;
                color: #FFFFFF;
                border: 1px solid #555;
                selection-background-color: #404040;
            }
        """
        )

    def add_log_entry(self, level: str, message: str, timestamp: float):
        """Add a log entry with proper formatting."""
        dt = datetime.fromtimestamp(timestamp)
        time_str = dt.strftime("%H:%M:%S")

        # Color based on log level
        if level == "DEBUG":
            color = "#808080"  # Grey
        elif level == "INFO":
            color = "#00FF00"  # Green
        elif level == "WARNING":
            color = "#FFFF00"  # Yellow
        elif level == "ERROR":
            color = "#FF0000"  # Red
        elif level == "CRITICAL":
            color = "#FF00FF"  # Magenta
        else:
            color = "#FFFFFF"  # White

        html_message = (
            f'<span style="color: {color};">[{time_str}] {level}: {message}</span><br>'
        )

        # Check if we need to remove old lines
        if self.line_count >= self.max_lines:
            # Remove first few lines to keep under limit
            cursor = self.textCursor()
            cursor.movePosition(cursor.Start)
            cursor.movePosition(cursor.Down, cursor.KeepAnchor, 100)  # Remove 100 lines
            cursor.removeSelectedText()
            self.line_count -= 100

        # Add to text edit
        self.moveCursor(self.textCursor().End)
        self.insertHtml(html_message)
        self.ensureCursorVisible()
        self.line_count += 1
