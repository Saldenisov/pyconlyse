"""Thorlabs KST101 neutral density filter, shared by V0 and VD2."""
import json
import threading
from tango import DevState
from tango.server import Device, attribute, command, device_property

if __package__:
    from .nd_filter import Filter
else:
    from nd_filter import Filter


class DS_Kinesis(Device):
    min_mm = device_property(dtype=float, default_value=0.)
    max_mm = device_property(dtype=float, default_value=6.)

    def init_device(self):
        if hasattr(self, "_filter"):
            self.delete_device()
        super().init_device()
        self._lock = threading.RLock()
        self._filter = Filter(self.min_mm, self.max_mm)
        self._quit = threading.Event()
        self._moving = False
        try:
            self.Reconnect()
        except Exception as exc:
            self._fault(exc)
        self._monitor = threading.Thread(target=self._watch_motion, daemon=True)
        self._monitor.start()

    def _watch_motion(self):
        while not self._quit.wait(.15):
            with self._lock:
                if self._filter.target is not None or self._moving:
                    try:
                        self._read()
                    except Exception as exc:
                        self._fault(exc)

    def delete_device(self):
        self._quit.set()
        if hasattr(self, "_monitor"):
            self._monitor.join(timeout=5)
        with self._lock:
            try:
                if self._filter.target is not None:
                    self._filter.stop()
            finally:
                self._filter.close()

    def _fault(self, error):
        self._moving = False
        self.set_state(DevState.FAULT)
        self.set_status(str(error))

    def _read(self):
        try:
            data = self._filter.read()
        except Exception as exc:
            self._fault(exc)
            raise
        if data["error"]:
            self._fault(data["error"])
        else:
            self._moving = data["moving"]
            self.set_state(DevState.MOVING if data["moving"] else DevState.ON)
            self.set_status(f"ND filter · {data['position_mm']:.5f} mm")
        return data

    @attribute(dtype=str)
    def filter_status(self):
        with self._lock:
            return json.dumps(self._read(), allow_nan=False)

    @attribute(dtype=float, unit="mm", format="%.5f")
    def position_mm(self):
        with self._lock:
            status = self._read()
            if status["position_mm"] is None:
                raise RuntimeError(status["error"])
            return status["position_mm"]

    @command(dtype_in=(float,))
    def MoveChecked(self, args):
        """Absolute mm target guarded by the exact displayed starting count."""
        if len(args) != 2:
            raise ValueError("Expected starting counts and absolute target in mm")
        with self._lock:
            self._filter.move(*args)
            self._read()

    @command
    def Stop(self):
        with self._lock:
            self._filter.stop()
            self._read()

    @command
    def Reconnect(self):
        with self._lock:
            try:
                self._filter.connect()
                self._read()
            except Exception as exc:
                self._fault(exc)
                raise


if __name__ == "__main__":
    DS_Kinesis.run_server()

