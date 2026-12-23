"""PyTango server for the Everest LeCroy WS10. No polling and no writes on startup."""
from contextlib import contextmanager
import json

import numpy as np
from tango import DevEncoded, DevState
from tango.server import Device, attribute, command, device_property

if __package__:
    from .vd2_profile import prepare
    from .wavesurfer import connect, snapshot
else:
    from vd2_profile import prepare
    from wavesurfer import connect, snapshot


class DS_LeCroy(Device):
    host = device_property(dtype=str, mandatory=True)
    serial = device_property(dtype=str, mandatory=True)
    port = device_property(dtype=int, default_value=1861)
    timeout_s = device_property(dtype=float, default_value=5.0)

    def init_device(self):
        super().init_device()
        try:
            self.Reconnect()
        except Exception:
            # Stay exported so that a powered-down instrument can reconnect.
            self.debug_stream("Scope unavailable during startup")

    @contextmanager
    def _session(self):
        try:
            with connect(self.host, self.serial, port=self.port, timeout=self.timeout_s) as scope:
                self.set_state(DevState.ON)
                self.set_status("Connected to " + scope.identity)
                yield scope
        except (OSError, RuntimeError, ValueError) as error:
            self.set_state(DevState.FAULT if isinstance(error, OSError) else DevState.ALARM)
            self.set_status(str(error))
            raise

    @command(dtype_out=str)
    def Reconnect(self):
        """Check model and serial number without changing acquisition."""
        with self._session() as scope:
            return scope.identity

    @attribute(dtype=str)
    def Identity(self):
        with self._session() as scope:
            return scope.identity

    @attribute(dtype=str)
    def TriggerMode(self):
        with self._session() as scope:
            return scope.read("TRMD")

    @TriggerMode.write
    def TriggerMode(self, value):
        with self._session() as scope:
            scope.set_mode(value)

    @attribute(dtype=float, unit="s/div")
    def TimeDiv(self):
        with self._session() as scope:
            return scope.number("TDIV")

    @TimeDiv.write
    def TimeDiv(self, value):
        with self._session() as scope:
            scope.set_number("TDIV", value)

    @attribute(dtype=float, unit="s")
    def TriggerDelay(self):
        with self._session() as scope:
            return scope.number("TRDL")

    @TriggerDelay.write
    def TriggerDelay(self, value):
        with self._session() as scope:
            scope.set_number("TRDL", value)

    @command(dtype_out=str)
    def GetSettings(self):
        """Current timebase, acquisition, trigger and four channels as JSON."""
        with self._session() as scope:
            return json.dumps(scope.settings(), allow_nan=False)

    @command(dtype_out=str)
    def PrepareVD2(self):
        """Check WS10 identity and apply the VD2 photodiode profile if needed."""
        with self._session() as scope:
            return json.dumps(prepare(scope), allow_nan=False)

    @command(dtype_in=str, dtype_out=str)
    def SetChannel(self, setting):
        """One setting, e.g. C2 VDIV 0.2, C2 OFST 0, C2 TRA ON, C3 TRLV 0.1 or C3 TRSL POS."""
        name, key, value = setting.upper().split()
        with self._session() as scope:
            if key == "TRA":
                return scope.set_trace(name, value)
            if key == "TRSL":
                return scope.set_slope(name, value)
            return str(scope.set_number(key, value, name))

    @command(dtype_in=str, dtype_out=str)
    def SetEdgeSource(self, source):
        """Select edge trigger C1-C4 with holdoff OFF. Use SetChannel for slope and level."""
        with self._session() as scope:
            return scope.set_edge_source(source)

    @command(dtype_in=str, dtype_out=(float,))
    def ReadWaveform(self, source):
        """Return [t0 seconds, dt seconds, volts0, volts1, ...] from the current trace."""
        with self._session() as scope:
            trace = scope.waveform(source)
            return np.concatenate(([trace.t0, trace.dt], trace.volts))

    @command(dtype_in=str, dtype_out=DevEncoded)
    def ReadSnapshot(self, sources):
        """C2,C3 etc. Return an NPZ of simultaneous traces. Does not stop the scope."""
        with self._session() as scope:
            return snapshot(scope, sources)


if __name__ == "__main__":
    try:
        from DeviceServers.base.tango_startup import launch
    except ModuleNotFoundError as error:
        # Keep standalone deployments without the Pyconlyse package runnable.
        if error.name != "DeviceServers":
            raise
        DS_LeCroy.run_server()
    else:
        launch(DS_LeCroy.run_server)
