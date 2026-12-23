#!/usr/bin/env python

import os
import sys
import time
from math import isfinite
from numbers import Integral
from pathlib import Path
from typing import Optional, Tuple, Union

from tango import AttrWriteType, DevState, DeviceProxy, DispLevel
from tango.server import attribute, command, device_property

p = os.path.realpath(__file__)
app_folder1 = Path(p).resolve().parents[3]
sys.path.append(str(app_folder1))

from DeviceServers.motion.owis.aggregator_backends import AggregatorBackendConnections
from DeviceServers.motion.owis.motion_result import MOTION_UNCONFIRMED, write_axis_position

try:
    from DeviceServers.base.motor import DS_MOTORIZED_MULTI_AXES
    from DeviceServers.base.hardware_lifecycle import (
        HardwareConnectionState,
        InitializationState,
    )
except ModuleNotFoundError:
    from base.motor import DS_MOTORIZED_MULTI_AXES
    from base.hardware_lifecycle import HardwareConnectionState, InitializationState


class DS_OWIS_Aggregator(DS_MOTORIZED_MULTI_AXES):
    """OWIS Aggregator DS.

    Presents a single 4-axis interface for legacy clients and routes axis calls:
    - axes 1..3 -> backend_three_axes_device (typically DS_OWIS_PS90_IP)
    - axis 4    -> backend_fourth_axis_device (typically DS_OWIS_PS90)
    """

    RULES = {
        **DS_MOTORIZED_MULTI_AXES.RULES,
        "stop_axis": [*DS_MOTORIZED_MULTI_AXES.RULES["stop_axis"], DevState.FAULT],
        # Allow turn_on when already ON so LabVIEW pre-move calls succeed
        "turn_on": [
            DevState.OFF,
            DevState.FAULT,
            DevState.STANDBY,
            DevState.INIT,
            DevState.ON,
        ],
        "ensure_on": [
            DevState.OFF,
            DevState.FAULT,
            DevState.STANDBY,
            DevState.INIT,
            DevState.ON,
        ],
        "get_controller_status": [
            # This is a virtual routing device. OFF can mean that a reachable
            # backend controller had no PDU power, not that its Tango server
            # disappeared. Keep read-only health polling alive to reconnect
            # when that power returns. Polling only probes the backends.
            DevState.OFF,
            DevState.STANDBY,
            DevState.ON,
            DevState.MOVING,
            DevState.RUNNING,
            DevState.INIT,
            DevState.FAULT,
        ],
    }

    backend_three_axes_device = device_property(
        dtype=str, default_value="manip/general/DS_OWIS_PS90_IP"
    )
    backend_fourth_axis_device = device_property(
        dtype=str, default_value="manip/general/DS_OWIS_PS90"
    )
    backend_timeout_ms = device_property(dtype=int, default_value=3000)
    reconnect_interval_seconds = device_property(dtype=float, default_value=5.0)
    recovery_connect_attempts = device_property(dtype=int, default_value=2)
    recovery_attempt_delay_seconds = device_property(dtype=float, default_value=0.5)

    _version_ = "0.1"
    _model_ = "OWIS Aggregator (3-axis TCP + 4th-axis USB/DLL)"

    @attribute(
        label="Axis 1 pos",
        dtype=float,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ_WRITE,
        polling_period=DS_MOTORIZED_MULTI_AXES.polling,
    )
    def pos1(self):
        if 1 not in self._delay_lines_parameters:
            return float("nan")
        return self._delay_lines_parameters[1]["position"]

    def write_pos1(self, pos):
        write_axis_position(self, 1, pos)

    @attribute(
        label="Axis 2 pos",
        dtype=float,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ_WRITE,
        polling_period=DS_MOTORIZED_MULTI_AXES.polling,
    )
    def pos2(self):
        if 2 not in self._delay_lines_parameters:
            return float("nan")
        return self._delay_lines_parameters[2]["position"]

    def write_pos2(self, pos):
        write_axis_position(self, 2, pos)

    @attribute(
        label="Axis 3 pos",
        dtype=float,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ_WRITE,
        polling_period=DS_MOTORIZED_MULTI_AXES.polling,
    )
    def pos3(self):
        if 3 not in self._delay_lines_parameters:
            return float("nan")
        return self._delay_lines_parameters[3]["position"]

    def write_pos3(self, pos):
        write_axis_position(self, 3, pos)

    @attribute(
        label="Axis 4 pos",
        dtype=float,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ_WRITE,
        polling_period=DS_MOTORIZED_MULTI_AXES.polling,
    )
    def pos4(self):
        if 4 not in self._delay_lines_parameters:
            return float("nan")
        return self._delay_lines_parameters[4]["position"]

    def write_pos4(self, pos):
        write_axis_position(self, 4, pos)

    def init_device(self):
        self._backend_connections = AggregatorBackendConnections(self)
        super().init_device()
        # Startup validates dependencies only.  It must not call ensure_on on
        # a backend whose physical controller may be intentionally unpowered.
        self.find_device()

    def register_variables_for_archive(self):
        from functools import partial

        super().register_variables_for_archive()
        archive_items = {}
        for axis in sorted(self._delay_lines_parameters.keys()):
            archive_items[f"position_axis_{axis}"] = (
                partial(self._get_pos_cached, axis),
                "float16",
            )
        self.archive_state.update(archive_items)

    def _get_pos_cached(self, axis: int):
        return float(self._delay_lines_parameters[axis]["position"])

    def _axis_route(self, axis: int) -> Tuple[Optional[str], Optional[int], Optional[str]]:
        axis_i = int(axis)
        if axis_i not in self._delay_lines_parameters:
            return None, None, f"Axis {axis_i} is not configured on {self.device_name}."
        if axis_i in (1, 2, 3):
            return "three", axis_i, None
        if axis_i == 4:
            return "four", 4, None
        return None, None, f"Unsupported axis {axis_i}."

    def _normalize_state(self, value) -> DevState:
        if isinstance(value, DevState):
            return value
        if isinstance(value, bool) or not isinstance(value, (Integral, str)):
            return DevState.FAULT
        try:
            iv = int(value)
        except Exception:
            return DevState.FAULT

        for st in (
            DevState.OFF,
            DevState.ON,
            DevState.STANDBY,
            DevState.INIT,
            DevState.MOVING,
            DevState.RUNNING,
            DevState.FAULT,
        ):
            try:
                if iv == int(st):
                    return st
            except Exception:
                pass

        # Backward compatibility with compact OWIS state mapping.
        if iv == 0:
            return DevState.OFF
        if iv == 1:
            return DevState.STANDBY
        if iv == 2:
            return DevState.INIT
        if iv == 3:
            return DevState.ON
        return DevState.FAULT

    def _command_ok(self, result) -> bool:
        if result is None:
            return True
        if isinstance(result, bool):
            return result
        if isinstance(result, (int, float)):
            return float(result) == 0.0
        txt = str(result).strip()
        return txt in ("0", "0.0", "")

    def _set_off_for_unpowered_backend(self, reason: str) -> str:
        message = f"OWIS aggregator is OFF because {reason}"
        return self._mark_hardware_power_off(message)

    def _resolve_axis_proxy(
        self, axis: int, *, for_stop: bool = False, for_poll: bool = False
    ) -> Tuple[Optional[DeviceProxy], Optional[int], Optional[str]]:
        backend_kind, backend_axis, route_error = self._axis_route(axis)
        if route_error:
            return None, None, route_error

        if for_stop:
            proxy = self._backend_connections.resolve_for_stop(backend_kind)
        else:
            proxy = self._backend_connections.resolve(backend_kind, for_poll=for_poll)
        if proxy is None:
            return None, None, (
                f"Backend '{backend_kind}' for axis {axis} is unavailable."
            )
        # resolve() probes again. A restart may have begun partway through a poll.
        if for_poll and self._backend_connections.waiting_for_axes():
            return None, None, "OWIS backend is not ready for axis reads"
        return proxy, backend_axis, None

    def find_device(self):
        state_ok = self.check_func_allowance(self.find_device)
        if state_ok != 1:
            self._device_id_internal, self._uri = -1, b""
            self.set_state(DevState.FAULT)
            return

        if self._backend_connections.refresh(force=True):
            self._device_id_internal, self._uri = 1, b"OWIS Aggregator"
            self.set_hardware_lifecycle(
                HardwareConnectionState.CONNECTED,
                InitializationState.NOT_REQUESTED,
                "OWIS backend transports are connected; aggregate axis initialisation has not been requested",
            )
            self.set_state(DevState.STANDBY)
        else:
            reason = self._backend_connections.unpowered_reason()
            if reason:
                self.set_hardware_lifecycle(
                    HardwareConnectionState.POWER_OFF,
                    InitializationState.NOT_REQUESTED,
                    reason,
                )
                self._set_off_for_unpowered_backend(reason)
            else:
                self._device_id_internal, self._uri = -1, b""
                self.set_hardware_lifecycle(
                    HardwareConnectionState.DISCONNECTED,
                    InitializationState.NOT_REQUESTED,
                    "one or more OWIS backend transports are unavailable",
                )
                self.set_state(DevState.FAULT)

    def turn_on_local(self) -> Union[int, str]:
        # Idempotent: if already ON just return success (LabVIEW calls turn_on before moves)
        if self.get_state() == DevState.ON:
            return 0

        if not self._backend_connections.refresh(force=True, activate=True):
            reason = self._backend_connections.unpowered_reason()
            if reason:
                self.set_hardware_lifecycle(
                    HardwareConnectionState.POWER_OFF,
                    InitializationState.NOT_REQUESTED,
                    reason,
                )
            else:
                self.set_hardware_lifecycle(
                    HardwareConnectionState.DISCONNECTED,
                    InitializationState.NOT_REQUESTED,
                    "one or more OWIS backend transports are unavailable",
                )
            self.set_state(DevState.FAULT)
            return (
                f"Could NOT turn on {self.device_name}: at least one backend is down."
            )

        self._device_id_internal, self._uri = 1, b"OWIS Aggregator"
        self.set_hardware_lifecycle(
            HardwareConnectionState.CONNECTED,
            InitializationState.IN_PROGRESS,
            "OWIS backend transports are connected; aggregate axis initialisation is in progress",
        )
        return self._poll_axes(activating=True)

    def turn_off_local(self) -> Union[int, str]:
        self._backend_connections.clear_connections()
        self._device_id_internal, self._uri = -1, b""
        self.set_hardware_lifecycle(
            HardwareConnectionState.DISCONNECTED,
            InitializationState.NOT_REQUESTED,
            "OWIS aggregate was turned off explicitly",
        )
        self.set_state(DevState.OFF)
        return 0

    @command
    def ensure_on(self):
        state_ok = self.check_func_allowance(self.ensure_on)
        if state_ok == 1:
            if self.get_state() != DevState.ON:
                self.turn_on()
            else:
                self.info(f"{self.device_name} already ON; ensure_on is a no-op.", True)

    def get_controller_status_local(self) -> Union[int, str]:
        now = time.monotonic()
        if not self._backend_connections.refresh(force=False):
            reason = self._backend_connections.unpowered_reason()
            if reason:
                self.set_hardware_lifecycle(
                    HardwareConnectionState.POWER_OFF,
                    InitializationState.NOT_REQUESTED,
                    reason,
                )
                self._set_off_for_unpowered_backend(reason)
                return 0
            self.set_hardware_lifecycle(
                HardwareConnectionState.DISCONNECTED,
                InitializationState.NOT_REQUESTED,
                "one or more OWIS backend transports are unavailable",
            )
            self.set_state(DevState.FAULT)
            return self._backend_connections.unavailable_status(now)

        return self._poll_axes()

    def _poll_axes(self, *, activating: bool = False) -> Union[int, str]:
        if self._backend_connections.waiting_for_axes():
            return self._wait_for_axes(activating)

        any_moving = False
        for axis in sorted(self._delay_lines_parameters):
            for read in (self.get_status_axis_local, self.read_position_axis_local):
                result = read(axis, for_poll=True)
                if result != 0:
                    if self._backend_connections.waiting_for_axes():
                        return self._wait_for_axes(activating)
                    self.set_state(DevState.FAULT)
                    self.set_hardware_lifecycle(
                        HardwareConnectionState.UNKNOWN,
                        InitializationState.FAILED,
                        result,
                    )
                    return result
            if self._delay_lines_parameters[axis]["state"] == DevState.MOVING:
                any_moving = True

        self.set_state(DevState.MOVING if any_moving else DevState.ON)
        self.set_hardware_lifecycle(
            HardwareConnectionState.READY,
            InitializationState.SUCCEEDED,
            "OWIS backends are connected and aggregate status is current",
        )
        return 0

    def _wait_for_axes(self, activating: bool) -> Union[int, str]:
        message = "Waiting for OWIS backends to accept axis reads"
        self.set_state(DevState.STANDBY)
        self.set_hardware_lifecycle(
            HardwareConnectionState.CONNECTED, InitializationState.PENDING, message
        )
        return message if activating else 0

    def init_axis_local(self, axis: int) -> Union[int, str]:
        proxy, backend_axis, error = self._resolve_axis_proxy(axis)
        if error:
            return error
        try:
            res = proxy.command_inout("init_axis", int(backend_axis))
            if not self._command_ok(res):
                return f"backend init_axis failed: {res}"
            return 0
        except Exception as e:
            return f"backend init_axis exception: {e}"

    def get_status_axis_local(
        self, axis: int, *, for_poll: bool = False
    ) -> Union[int, str]:
        proxy, backend_axis, error = self._resolve_axis_proxy(axis, for_poll=for_poll)
        if error:
            self._delay_lines_parameters[axis]["state"] = DevState.FAULT
            return error
        try:
            state_raw = proxy.command_inout("get_status_axis", int(backend_axis))
            state = self._normalize_state(state_raw)
            self._delay_lines_parameters[axis]["state"] = state
            if for_poll and state not in (
                DevState.OFF, DevState.STANDBY, DevState.INIT,
                DevState.ON, DevState.MOVING, DevState.RUNNING,
            ):
                return f"backend get_status_axis reported {state_raw!r} for axis {axis}"
            return 0
        except Exception as e:
            self._delay_lines_parameters[axis]["state"] = DevState.FAULT
            return f"backend get_status_axis exception: {e}"

    def read_position_axis_local(
        self, axis: int, *, for_poll: bool = False
    ) -> Union[int, str]:
        proxy, backend_axis, error = self._resolve_axis_proxy(axis, for_poll=for_poll)
        if error:
            return error
        try:
            raw = proxy.command_inout("read_position_axis", int(backend_axis))
            pos = float(raw)
            if isinstance(raw, bool) or not isfinite(pos):
                return f"backend read_position_axis returned invalid position {raw!r}"
            self._delay_lines_parameters[axis]["position"] = pos
            return 0
        except Exception as e:
            return f"backend read_position_axis exception: {e}"

    def set_param_axis_local(self, axis: int) -> Union[int, str]:
        proxy, backend_axis, error = self._resolve_axis_proxy(axis)
        if error:
            return error
        try:
            res = proxy.command_inout("set_param_axis", int(backend_axis))
            if not self._command_ok(res):
                return f"backend set_param_axis failed: {res}"
            return 0
        except Exception as e:
            return f"backend set_param_axis exception: {e}"

    def turn_on_axis_local(self, axis: int) -> Union[int, str]:
        proxy, backend_axis, error = self._resolve_axis_proxy(axis)
        if error:
            return error
        try:
            res = proxy.command_inout("turn_on_axis", int(backend_axis))
            if not self._command_ok(res):
                return f"backend turn_on_axis failed: {res}"
            self._delay_lines_parameters[axis]["state"] = DevState.ON
            return 0
        except Exception as e:
            return f"backend turn_on_axis exception: {e}"

    def turn_off_axis_local(self, axis: int) -> Union[int, str]:
        proxy, backend_axis, error = self._resolve_axis_proxy(axis)
        if error:
            return error
        try:
            res = proxy.command_inout("turn_off_axis", int(backend_axis))
            if not self._command_ok(res):
                return f"backend turn_off_axis failed: {res}"
            self._delay_lines_parameters[axis]["state"] = DevState.OFF
            return 0
        except Exception as e:
            return f"backend turn_off_axis exception: {e}"

    def move_axis_local(self, args) -> Union[int, str]:
        axis = int(args[0])
        pos = float(args[1])
        with self._get_lifecycle_lock():
            stop_token = getattr(self, "_axis_stop_tokens", {}).get(axis, 0)
        proxy, backend_axis, error = self._resolve_axis_proxy(axis)
        if error:
            return error
        # A concurrent Stop can finish during a slow ping or backend lookup.
        # Check again before dispatch without holding the lock across Tango I/O.
        with self._get_lifecycle_lock():
            active = getattr(self, "_active_axis_motion_operation_ids", {}).get(axis)
            stopped = getattr(self, "_stopped_axis_motion_operation_ids", {}).get(axis)
            if (
                axis in getattr(self, "_axis_stop_in_progress", {})
                or getattr(self, "_axis_stop_tokens", {}).get(axis, 0) != stop_token
                or (active is not None and stopped == active)
            ):
                return f"Axis {axis} move not dispatched: Stop requested."
        try:
            res = proxy.command_inout("move_axis", [float(backend_axis), float(pos)])
            if not self._command_ok(res):
                if MOTION_UNCONFIRMED in str(res):
                    self._delay_lines_parameters[axis]["state"] = DevState.FAULT
                return f"backend move_axis failed: {res}"
            self._delay_lines_parameters[axis]["state"] = DevState.MOVING
            return 0
        except Exception as e:
            return f"backend move_axis exception: {e}"

    def stop_axis_local(self, axis: int) -> Union[int, str]:
        try:
            proxy, backend_axis, error = self._resolve_axis_proxy(axis, for_stop=True)
            if error:
                return error
            res = proxy.command_inout("stop_axis", int(backend_axis))
            if not self._command_ok(res):
                return f"backend stop_axis failed: {res}"
            # Acknowledging Stop does not establish a fresh stationary state.
            return 0
        except Exception as e:
            return f"backend stop_axis exception: {e}"

    def define_position_axis_local(self, args) -> Union[int, str]:
        axis = int(args[0])
        pos = float(args[1])
        proxy, backend_axis, error = self._resolve_axis_proxy(axis)
        if error:
            return error
        try:
            res = proxy.command_inout(
                "define_position_axis", [float(backend_axis), float(pos)]
            )
            if not self._command_ok(res):
                return f"backend define_position_axis failed: {res}"
            self._delay_lines_parameters[axis]["position"] = pos
            return 0
        except Exception as e:
            return f"backend define_position_axis exception: {e}"


def main(device_name=None):
    if device_name:
        sys.argv.append(device_name)
    DS_OWIS_Aggregator.run_server()


if __name__ == "__main__":
    DS_OWIS_Aggregator.run_server()
