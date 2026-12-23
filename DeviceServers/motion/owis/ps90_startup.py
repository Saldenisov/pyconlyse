"""Scheduled PS90 TCP setup on the existing power monitor thread."""

import tango
from tango import DevState

from DeviceServers.base.hardware_lifecycle import HardwareConnectionState, InitializationState
from DeviceServers.base.power_dependency import PowerDependencyState
from .ps90_vendor import time_ps_delay

_DONE = object()


class AutomaticSetup:
    """Reserve one verified session while yielding to Tango between setup stages."""

    def __init__(self, device):
        self.device = device
        self.adapter = device.lib
        self.connection = self.adapter._controller._socket
        self.cancelled = False

    def _session_valid(self):
        controller = self.adapter._controller
        return (
            self.device.lib is self.adapter
            and controller._socket is self.connection
            and controller.connected
            and controller.synchronized
        )

    def _steps(self):
        device = self.device
        if not device._delay_lines_parameters:
            raise RuntimeError("no valid axis configuration")
        for axis in sorted(device._delay_lines_parameters):
            # Discovery retired old followers. Only Stop may access an axis
            # through a public command while this setup owns the session.
            code = yield from self.adapter.motor_init_steps(axis)
            if code:
                device._delay_lines_parameters[axis]["state"] = DevState.FAULT
                raise RuntimeError(f"axis {axis} init failed: {device._error_OWIS_ps90(code, 1)}")
            yield None
            result = yield from device._configure_axis_steps(axis, automatic=True)
            if result != 0:
                raise RuntimeError(f"axis {axis} configuration failed: {result}")
            yield None

    def run(self, stop_event):
        device = self.device
        steps = self._steps()
        delay = None
        # None separates motor and parameter stages. Numeric delays release both
        # locks during current verification and ASTAT polls, without extra PDU I/O.
        while not stop_event.wait(delay or time_ps_delay):
            if device._automatic_setup is not self:
                return
            if delay is None:
                previous = device._power_dependency_state
                try:
                    power = device._read_power_dependency_state()
                except Exception as error:
                    power = PowerDependencyState(True, None, f"PDU read failed: {error}")
                if stop_event.is_set():
                    return
            with tango.AutoTangoMonitor(device):
                if stop_event.is_set() or device._automatic_setup is not self:
                    return
                with device._get_lifecycle_lock():
                    try:
                        if delay is None:
                            if previous is not device._power_dependency_state:
                                # A newer supply transition owns the state and
                                # its settling deadline. Don't apply a stale read.
                                if device._power_probe_pending or device._power_dependency_state.powered is not True:
                                    device._automatic_setup = None
                                    return
                                continue
                            device._apply_power_dependency_state(power)
                            if power.powered is not True:
                                device._automatic_setup = None
                                return
                        if self.cancelled:
                            self._fail("OWIS automatic setup cancelled by Stop", DevState.STANDBY)
                            return
                        if (
                            not self._session_valid()
                            or device.get_state() != DevState.STANDBY
                            or device._power_probe_pending
                        ):
                            self._fail("OWIS verified session changed during automatic setup")
                            return
                        delay = next(steps, _DONE)
                    except Exception as error:
                        self._fail(f"OWIS automatic setup failed: {error}")
                        return
                    if delay is _DONE:
                        self._complete()
                        return

    def _fail(self, message, state=DevState.FAULT):
        device = self.device
        device._automatic_setup = None
        device._power_dependency_status = device._last_fault_recovery_error = message
        connection = HardwareConnectionState.CONNECTED
        if not self._session_valid():
            state = DevState.FAULT
            connection = HardwareConnectionState.DISCONNECTED
            device._controller_connection_status = message
        device.set_state(state)
        device.set_hardware_lifecycle(connection, InitializationState.FAILED, message)
        device.error(message)

    def _complete(self):
        device = self.device
        device._automatic_setup = None
        device._next_fault_recovery_at = 0.0
        device._fault_recovery_attempts = 0
        device._last_fault_recovery_error = ""
        detail = device._power_dependency_state.detail
        device.set_hardware_lifecycle(
            HardwareConnectionState.READY, InitializationState.SUCCEEDED,
            f"{detail}; safe probe and automatic operational initialisation succeeded",
        )
        device.set_state(DevState.ON)
        device._power_dependency_status = (
            f"{detail}; safe probe succeeded; device was turned ON automatically"
        )
        device.info(device._power_dependency_status, True)
        device.fix_state()
