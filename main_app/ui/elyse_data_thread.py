"""ZeroMQ receiver for desktop ELYSE telemetry."""

import zmq
from PyQt5.QtCore import QThread, pyqtSignal


class ElyseDataThread(QThread):
    """Thread handling ELYSE ZMQ data (legacy-compatible)."""

    data_signal = pyqtSignal(str)

    def __init__(self, zmq_address: str = "tcp://129.175.100.128:6050"):
        super().__init__()
        self.zmq_address = zmq_address
        self.running = False

    def run(self):
        context = None
        socket = None
        try:
            context = zmq.Context()
            socket = context.socket(zmq.PULL)
            # Proper cleanup options
            socket.setsockopt(zmq.LINGER, 1000)
            socket.setsockopt(zmq.RCVTIMEO, 1000)
            try:
                socket.bind(self.zmq_address)
            except zmq.ZMQError:
                # Fallback to local
                alt = "tcp://127.0.0.1:6051"
                try:
                    socket.bind(alt)
                    self.zmq_address = alt
                except zmq.ZMQError:
                    return
            self.running = True
            while self.running:
                try:
                    msg = socket.recv_string(flags=0)
                    if self.running:
                        self.data_signal.emit(msg)
                except zmq.Again:
                    continue
                except zmq.ZMQError as e:
                    if e.errno == zmq.ETERM:
                        break
                except Exception:
                    self.msleep(100)
        finally:
            try:
                if socket:
                    socket.close()
            except Exception:
                pass
            try:
                if context:
                    context.term()
            except Exception:
                pass

    def stop(self):
        self.running = False
