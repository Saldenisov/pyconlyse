"""Track unresolved OWIS stops across parallel Working preset operations."""

from threading import Lock


class AxisStops:
    """Only update ownership under the lock. Stop commands run independently."""

    def __init__(self):
        self._lock = Lock()
        self._pending = {}

    def begin(self, controller, device, axis):
        with self._lock:
            self._pending[id(device), axis] = (device, axis)
            controller._unconfirmed_axis_stop = next(iter(self._pending.values()))

    def confirm(self, controller, device, axis):
        with self._lock:
            del self._pending[id(device), axis]
            controller._unconfirmed_axis_stop = next(iter(self._pending.values()), None)

    def pending(self):
        with self._lock:
            return tuple(self._pending.values())
