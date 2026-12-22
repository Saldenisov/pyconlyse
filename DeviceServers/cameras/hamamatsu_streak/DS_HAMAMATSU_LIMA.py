"""Separate VD2 Tango server for LImA Hamamatsu dark qualification.

The original DCAM class supplies the VD2 wire protocol, C13410 owner, serialized
worker and timeout handling. Only this subclass loads the LImA readout.
"""

import json

from tango import DevState
from tango.server import attribute, command, device_property

from .DS_HAMAMATSU_DCAM import DS_HAMAMATSU_DCAM
from .lima_readout import LimaReadout


class DS_HAMAMATSU_LIMA(DS_HAMAMATSU_DCAM):
    """Closed-shutter Focus and externally triggered C13410 Single sweeps."""

    detector_serial = device_property(dtype=str, default_value="303256")
    detector_backend = device_property(dtype=str, default_value="disabled")
    backup_device = device_property(dtype=str, default_value="vd2/camera/dcam")

    def init_device(self):
        super().init_device()
        self._backup_proxy = None
        self.set_status(
            "LImA closed. OpenReadout requires an explicit detector backend."
        )

    def _claim_backup(self):
        from tango import DeviceProxy, DevSource

        proxy = DeviceProxy(self.backup_device)
        proxy.set_timeout_millis(3000)
        proxy.set_source(DevSource.DEV)
        if proxy.is_locked():
            raise RuntimeError("Backup DCAM server is locked by another session")
        proxy.lock()
        self._backup_proxy = proxy
        if (
            proxy.state() != DevState.OFF
            or proxy.read_attribute("AcquisitionActive").value
        ):
            raise RuntimeError("Close the backup DCAM readout before starting LImA")

    def _release_backup(self):
        if self._backup_proxy is not None:
            self._backup_proxy.unlock()
            self._backup_proxy = None

    def _open(self):
        if self.detector_backend not in ("hamamatsu", "simulator"):
            raise RuntimeError("Select hamamatsu or simulator explicitly")
        simulated = self.detector_backend == "simulator"
        try:
            if not simulated:
                self._claim_backup()
            camera = LimaReadout(simulator=simulated, serial=self.detector_serial)
            self._camera = camera
            self._detector_size = camera.get_detector_size()
            self._sensor_roi = camera.get_roi()
            self._exposure_ms = self._read_exposure_ms()
            self._model, self._serial = camera.model, camera.serial
        except BaseException:
            if self._camera is None:
                self._release_backup()
            raise

    def _close(self, keep_shutter=False):
        super()._close(keep_shutter=False)
        self._release_backup()

    @attribute(name="ReadoutBackend", dtype=str)
    def readout_backend(self):
        return "LImA/" + self.detector_backend

    @command(dtype_out=str)
    def ReadoutConfiguration(self):
        data = json.loads(super().ReadoutConfiguration())
        data.update(
            backend="LImA/" + self.detector_backend,
            timestamp_source="LImA acquisition-relative microseconds",
            stamp_source="LImA zero-based acquisition frame number",
            dark_only=True,
        )
        return json.dumps(data)

    def _configured_mcp_gain_limit(self):
        return 0

    def _set_live_shutter(self, value):
        if value != "Closed":
            raise RuntimeError("LImA qualification requires a closed streak shutter")
        return super()._set_live_shutter(value)

    def _apply_head_control(self, field, value):
        raise RuntimeError("Head controls are disabled during LImA qualification")

    def _start_synchronized_live(
        self,
        time_range,
        accept_open=False,
        software_rate=None,
        open_shutter=True,
        gate="Normal",
        trigger="Single",
    ):
        if self.detector_backend != "hamamatsu":
            raise RuntimeError(
                "The simulator must never access the physical streak head"
            )
        if (
            accept_open
            or open_shutter
            or software_rate is not None
            or gate != "Normal"
            or trigger != "Single"
        ):
            raise RuntimeError(
                "Use StartSynchronizedLiveWithClosedShutterAt and external CCD pulses"
            )
        super()._start_synchronized_live(time_range, open_shutter=False)


if __name__ == "__main__":
    DS_HAMAMATSU_LIMA.run_server()
