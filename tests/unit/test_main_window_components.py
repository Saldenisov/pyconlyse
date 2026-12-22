"""Headless desktop contracts without starting the main window or a network thread."""

import os
from unittest.mock import Mock, call

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt5")
from PyQt5.QtWidgets import QApplication
import zmq

from main_app.core.async_manager import ConnectionStatus
from main_app.ui.main_window import ElyseDataThread, LedIndicator, LogViewer, StatusIndicator, ThreadSafeSignals


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("status", list(ConnectionStatus))
def test_connection_indicator_preserves_every_status(application, status):
    indicator = StatusIndicator("database")
    indicator.set_status(status)
    assert indicator.text() == "Database\n" + status.name
    assert (indicator.width(), indicator.height()) == (150, 30)
    indicator.close()


def test_led_and_log_signal(application):
    led = LedIndicator(18)
    assert "#CCCCCC" in led.styleSheet()
    led.set_on()
    assert "#2ECC71" in led.styleSheet()
    led.set_error()
    assert "#E74C3C" in led.styleSheet()
    signals = ThreadSafeSignals()
    log = LogViewer()
    signals.log_message.connect(log.add_log_entry)
    signals.log_message.emit("WARNING", "offline fixture", 123456789.0)
    assert "WARNING: offline fixture" in log.toPlainText()
    assert log.line_count == 1 and log.isReadOnly()
    led.close()
    log.close()


def test_telemetry_uses_loopback_on_bind_failure_and_closes_socket(application, monkeypatch):
    context = Mock()
    socket = context.socket.return_value
    monkeypatch.setattr(zmq, "Context", Mock(return_value=context))
    socket.bind.side_effect = [zmq.ZMQError(), None]
    socket.recv_string.side_effect = ["sample", zmq.ZMQError(zmq.ETERM)]
    reader = ElyseDataThread("inproc://test")
    messages = []
    reader.data_signal.connect(messages.append)
    reader.data_signal.connect(lambda _: reader.stop())
    reader.run()
    assert messages == ["sample"]
    assert socket.bind.call_args_list == [call("inproc://test"), call("tcp://127.0.0.1:6051")]
    assert not reader.running
    socket.close.assert_called_once_with()
    context.term.assert_called_once_with()
