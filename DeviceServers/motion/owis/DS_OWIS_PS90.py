#!/usr/bin/env python


import os
import sys
from math import isfinite
from numbers import Real
from pathlib import Path

p = os.path.realpath(__file__)

app_folder = Path(p).resolve().parents[0]
app_folder1 = Path(p).resolve().parents[3]
sys.path.append(str(app_folder1))

from threading import Thread, current_thread
from time import sleep
from typing import Tuple, Union

import tango
from tango import AttrWriteType, DevState, DeviceProxy, DispLevel
from tango.server import attribute, device_property, command

from DeviceServers.motion.owis.ps90_connection import (
    check_controller_connection,
    discover_controller,
    recover_controller_connection,
    retire_tcp_session,
)
from DeviceServers.motion.owis.motion_result import MOTION_NOT_DISPATCHED, write_axis_position
from DeviceServers.motion.owis.ps90_dispatch import MoveToken, submit_move, transport as _transport
from DeviceServers.motion.owis.ps90_follow import Follow, retire_followers, track_axis_update
from DeviceServers.motion.owis.ps90_startup import AutomaticSetup
from DeviceServers.motion.owis.ps90_tcp_adapter import _PS90TcpAdapter, run_synchronously
from DeviceServers.motion.owis.ps90_vendor import PS90VendorCalls

try:
    from DeviceServers.base.motor import DS_MOTORIZED_MULTI_AXES
    from DeviceServers.base.hardware_lifecycle import (
        HardwareConnectionState,
        InitializationState,
    )
except ModuleNotFoundError:
    from base.motor import DS_MOTORIZED_MULTI_AXES
    from base.hardware_lifecycle import HardwareConnectionState, InitializationState


class DS_OWIS_PS90(DS_MOTORIZED_MULTI_AXES, PS90VendorCalls):
    """ "
    Device Server (Tango) which controls the OWIS delay lines using ps90.dll
    """

    RULES = {
        **DS_MOTORIZED_MULTI_AXES.RULES,
        # Idempotent bring-up command: allowed even when already ON
        "ensure_on": [
            DevState.OFF,
            DevState.FAULT,
            DevState.STANDBY,
            DevState.INIT,
            DevState.ON,
        ],
        # A failed health query must not disable Stop on the existing connection.
        "stop_axis": [*DS_MOTORIZED_MULTI_AXES.RULES["stop_axis"], DevState.FAULT],
        # Keep status polling active in FAULT so reconnection logic can self-heal.
        "get_controller_status": [
            DevState.ON,
            DevState.MOVING,
            DevState.RUNNING,
            DevState.INIT,
            DevState.FAULT,
        ],
    }

    baudrate = device_property(dtype=int, default_value=9600)
    com_port = device_property(dtype=int, default_value=4)
    interface = device_property(dtype=int, default_value=0)
    control_unit_id = device_property(dtype=int, default_value=1)
    serial_number = device_property(dtype=int)
    transport = device_property(dtype=str, default_value="tcp")
    controller_ip = device_property(dtype=str, default_value="")
    controller_port = device_property(dtype=int, default_value=8777)
    tcp_timeout = device_property(dtype=float, default_value=5.0)
    tcp_command_delay = device_property(dtype=float, default_value=0.005)
    tcp_velocity_scale = device_property(dtype=float, default_value=16.0)
    tcp_velocity_scale_map = device_property(dtype=str, default_value="")
    allow_high_current_level = device_property(dtype=bool, default_value=False)
    ovis_tcp_strict_init_profile = device_property(dtype=bool, default_value=True)
    ovis_tcp_current_level = device_property(dtype=int, default_value=0)
    ovis_tcp_hold_current_percent = device_property(dtype=int, default_value=38)
    ovis_tcp_drive_current_percent = device_property(dtype=int, default_value=50)
    ovis_tcp_init_ready_timeout = device_property(dtype=float, default_value=6.0)
    ovis_tcp_init_poll_interval = device_property(dtype=float, default_value=0.05)
    ovis_tcp_keep_motor_on = device_property(dtype=bool, default_value=True)
    power_dependency_device = device_property(dtype=str, default_value="")
    power_dependency_output_id = device_property(dtype=int, default_value=0)
    recovery_connect_attempts = device_property(dtype=int, default_value=3)
    recovery_attempt_delay_seconds = device_property(dtype=float, default_value=1.0)
    recovery_pause_seconds = device_property(dtype=float, default_value=8.0)

    _version_ = "0.3"
    _model_ = "OWIS controller PS90 multi-axes 4 axes"
    recovery_fault_threshold = 3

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
        # Some installations use only 3 axes for this device instance.
        if 4 not in self._delay_lines_parameters:
            return float("nan")
        return self._delay_lines_parameters[4]["position"]

    def write_pos4(self, pos):
        write_axis_position(self, 4, pos)

    def get_pos(self, axis):
        return self._delay_lines_parameters[axis]["position"]

    def init_device(self):
        self._automatic_setup = None
        retire_followers(self)
        # A failed reparse must not leave the previous session's axis settings.
        self._delay_lines_parameters = {}
        self._next_recovery_attempt_ts = 0.0
        self._last_recovery_wait_log_ts = 0.0
        self._controller_connection_status = "initialising"
        # The base class performs passive discovery after checking the PDU.
        # Rediscovery here used to replace its socket and hide startup faults.
        super().init_device()

    def delete_device(self):
        self._automatic_setup = None
        retire_followers(self)
        super().delete_device()

    def _deferred_power_turn_on(self):
        if not self._is_tcp_backend_active() or not hasattr(tango, "AutoTangoMonitor"):
            return None
        setup = AutomaticSetup(self)
        self.set_hardware_lifecycle(
            HardwareConnectionState.CONNECTED,
            InitializationState.IN_PROGRESS,
            "OWIS transport connected; axis initialisation is in progress",
        )
        self._automatic_setup = setup
        return setup.run

    def _power_dependency_allows_hardware_operation(self, *, force=False):
        # Controller polling, recover and turn_on check power before their rules.
        if getattr(self, "_automatic_setup", None) is not None:
            return False
        return super()._power_dependency_allows_hardware_operation(force=force)

    def check_func_allowance(self, func):
        if (
            getattr(self, "_automatic_setup", None) is not None
            and func.__name__ not in ("stop_axis", "turn_off")
        ):
            return -1
        return super().check_func_allowance(func)

    def _read_power_dependency_state(self) -> tuple[Union[bool, None], str]:
        """Read configured Netio output without changing it.

        A controller without supply voltage is expected to be unavailable.  A
        configured PDU dependency lets the server report OFF rather than
        treating that condition as a communication/recovery failure.
        """
        return super()._read_power_dependency_state()

    @staticmethod
    def _power_dependency_proxy(device_name: str):
        return DeviceProxy(device_name)

    def _handle_power_dependency_off(self, detail: str) -> None:
        self._set_off_for_unpowered_controller(detail)

    def _handle_power_dependency_unavailable(self, detail: str) -> None:
        retire_followers(self)
        self._controller_connection_status = f"Power dependency is unavailable: {detail}"
        super()._handle_power_dependency_unavailable(detail)

    def probe_powered_hardware(self) -> Union[int, str]:
        """Verify the settled controller before any configured automatic turn_on."""
        if discover_controller(self, verify_tcp=True) is False:
            return "OWIS discovery denied in current state"
        if self._device_id_internal == -1:
            return "OWIS controller did not respond after power was restored"
        return 0

    def _set_off_for_unpowered_controller(self, detail: str) -> str:
        retire_followers(self)
        retire_tcp_session(self)
        message = f"OWIS controller power is OFF ({detail}); connection is intentionally skipped."
        self._controller_connection_status = message
        return self._mark_hardware_power_off(message)

    @attribute(
        label="Controller connection status",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
        polling_period=DS_MOTORIZED_MULTI_AXES.polling,
        doc="Power-aware OWIS connection diagnostic without initiating recovery.",
    )
    def controller_connection_status(self):
        return getattr(self, "_controller_connection_status", "initialising")

    def register_variables_for_archive(self):
        from functools import partial

        super().register_variables_for_archive()
        archive_items = {}
        for axis in sorted(self._delay_lines_parameters.keys()):
            archive_items[f"position_axis_{axis}"] = (partial(self.get_pos, axis), "float16")
        self.archive_state.update(archive_items)

    def find_device(self):
        discover_controller(self)

    def turn_on_local(self) -> Union[int, str]:
        power_is_on, power_detail = self._read_power_dependency_state()
        if power_is_on is False:
            return self._set_off_for_unpowered_controller(power_detail)
        if self._device_id_internal == -1:
            self.info(f"Searching for device: {self.device_id}", True)
            self.find_device()

        if self._device_id_internal == -1:
            self.set_state(DevState.FAULT)
            return f"Could NOT turn on {self.device_name}: Device could not be found."

        if not self._delay_lines_parameters:
            message = "OWIS has no valid axis configuration"
            self.set_state(DevState.FAULT)
            self.set_hardware_lifecycle(
                HardwareConnectionState.CONNECTED, InitializationState.FAILED, message
            )
            return message

        self.set_state(DevState.ON)
        self.set_hardware_lifecycle(
            HardwareConnectionState.CONNECTED,
            InitializationState.IN_PROGRESS,
            "OWIS transport connected; axis initialisation is in progress",
        )
        init_errors = []
        for axis in sorted(self._delay_lines_parameters.keys()):
            try:
                res = self.init_axis_local(int(axis))
            except Exception as e:
                res = f"exception during init: {e}"
            if res != 0:
                err = f"axis {axis} init failed: {res}"
                init_errors.append(err)
                self.error(f"{self.device_name} {err}")
        if init_errors:
            self.set_state(DevState.FAULT)
            self.set_hardware_lifecycle(
                HardwareConnectionState.CONNECTED,
                InitializationState.FAILED,
                "; ".join(init_errors),
            )
            return (
                f"Could NOT turn on {self.device_name}: "
                + "; ".join(init_errors)
            )
        self.set_hardware_lifecycle(
            HardwareConnectionState.READY,
            InitializationState.SUCCEEDED,
            "OWIS controller connected and configured axes are initialised",
        )
        return 0

    def turn_off_local(self) -> Union[int, str]:
        pending = getattr(self, "_automatic_setup", None) is not None or getattr(
            self, "_power_probe_pending", False
        )
        if pending:
            self._automatic_setup = None
            self._power_probe_pending = False
            self._power_probe_due_at = 0.0
            self._power_dependency_status = "OWIS automatic setup cancelled by turn_off"
            self.set_hardware_lifecycle(
                HardwareConnectionState.UNKNOWN, InitializationState.NOT_REQUESTED,
                self._power_dependency_status,
            )
        retire_followers(self)
        self._device_id_internal = -1
        res, comments = self._disconnect_ps90(self.control_unit_id)
        if res:
            self.set_state(DevState.OFF)
            if pending:
                self._controller_connection_status = "OWIS transport disconnected by turn_off"
                self.set_hardware_lifecycle(
                    HardwareConnectionState.DISCONNECTED, InitializationState.NOT_REQUESTED,
                    self._controller_connection_status,
                )
            return 0
        self.set_state(DevState.FAULT)
        return comments

    def _attempt_recover_connection(self) -> bool:
        retire_followers(self)
        return recover_controller_connection(self)

    def is_ensure_on_allowed(self):
        return self.check_func_allowance(self.ensure_on) == 1

    @command
    def ensure_on(self):
        """Ensure the controller is ON (idempotent).

        If already ON, this is a no-op. Otherwise, delegates to turn_on().
        """
        state_ok = self.check_func_allowance(self.ensure_on)
        if state_ok == 1:
            if self.get_state() != DevState.ON:
                self.turn_on()
            else:
                self.info(f"{self.device_name} already ON; ensure_on is a no-op.", True)

    def get_controller_status_local(self) -> Union[int, str]:
        try:
            result, read_axes = check_controller_connection(self)
        except Exception:
            retire_followers(self)
            raise
        if not read_axes:
            retire_followers(self)
            return result
        # The lifecycle lock covers this poll. The first ASTAT contains all
        # slots. Never reuse it for a motion decision, follower or direct read.
        ready_slots = ()
        for index, (axis, params) in enumerate(self._delay_lines_parameters.items()):
            reads = (self.get_status_axis_local, self.read_position_axis_local)
            if axis in ready_slots:
                params["state"] = DevState.ON
                reads = (self.read_position_axis_local,)
            for read in reads:
                read(axis)
                if self._is_tcp_backend_active() and not self.lib._controller.synchronized:
                    # The serial probe preceded this loss. Leave the existing
                    # socket available for Stop and defer recovery to later polls.
                    retire_followers(self)
                    self._status_check_fault += 1
                    self._delay_lines_parameters[axis]["state"] = DevState.FAULT
                    self.set_state(DevState.FAULT)
                    detail = f"Connection with PS90 is lost: TCP framing lost while polling axis {axis}"
                    self._controller_connection_status = detail
                    self.set_hardware_lifecycle(
                        HardwareConnectionState.DISCONNECTED, InitializationState.UNKNOWN, detail
                    )
                    return detail
            if (
                index == 0 and self._is_tcp_backend_active()
                and len(self._delay_lines_parameters) > 1
                and params["state"] == DevState.ON
                and not getattr(self, "follow", None)
                and not getattr(self, "_active_axis_motion_operation_ids", None)
                and not getattr(self, "_axis_stop_in_progress", None)
            ):
                ready_slots = self.lib.ready_slots_for_poll()
        # A fresh serial number cannot validate a failed current or axis setup.
        if not self._delay_lines_parameters:
            return "OWIS has no valid axis configuration"
        if getattr(self, "_initialization_state", None) == InitializationState.FAILED.value:
            return "OWIS axis initialisation failed; explicit turn_on required"
        return result

    def _is_tcp_backend_active(self) -> bool:
        return isinstance(getattr(self, "lib", None), _PS90TcpAdapter)

    def _keep_motor_powered(self, axis: int) -> bool:
        if self._is_tcp_backend_active() and bool(
            getattr(self, "ovis_tcp_keep_motor_on", True)
        ):
            return True
        param = self._delay_lines_parameters.get(axis, {})
        return bool(param.get("keep_on", False))

    def init_axis_local(self, axis: int) -> Union[int, str]:
        with track_axis_update(self, axis) as update:
            res, comments = self._motor_init_ps90(self.control_unit_id, axis)
            if update is not None:
                update.superseded = bool(res)
        if not res:
            result = f"ERROR: Device {self.device_name} motor_init for axis {axis} func did NOT work: {comments}."
            self.error(result)
            self._delay_lines_parameters[axis]["state"] = DevState.FAULT
            return result
        return run_synchronously(self._configure_axis_steps(axis))

    def _configure_axis_steps(self, axis, *, automatic=False):
        res, comments = self._set_target_mode_ps90(self.control_unit_id, axis, 1)
        if not res:
            result = (
                f"ERROR: Device {self.device_name} set_target_mode to ABS for axis {axis} "
                f"did NOT work {comments}."
            )
            self.error(result)
        else:
            self._delay_lines_parameters[axis]["state"] = DevState.INIT
            if automatic:
                res = yield from self._parameter_steps(axis)
            else:
                res = self.set_param_axis(axis)
            result = 0 if res == "0" else res
        if not self._keep_motor_powered(axis):
            self._motor_off_ps90(self.control_unit_id, axis)
        return result

    def get_status_axis_local(self, axis: int) -> Union[int, str]:
        with track_axis_update(self, axis) as sample:
            res, comments = self._get_axis_state_ps90(self.control_unit_id, axis)
            # PS90 returns False alongside its read error. It must not be
            # confused with the valid integer 0 (inactive axis).
            if comments or isinstance(res, bool) or res not in (0, 1, 2, 3):
                error = f"Could not read OWIS axis {axis} state: {comments or repr(res)}"
                self._delay_lines_parameters[axis]["state"] = DevState.FAULT
                self.error(error)
                return error
            self._delay_lines_parameters[axis]["state"] = (
                DevState.OFF, DevState.STANDBY, DevState.INIT, DevState.ON
            )[int(res)]
            if sample is not None:
                sample.valid = res == 3 and (
                    not self._is_tcp_backend_active() or self.lib.axis_ready_for_follow(axis)
                )
            return 0

    def read_position_axis_local(self, axis: int) -> Union[int, str]:
        with track_axis_update(self, axis) as sample:
            res, com = self._get_pos_ex_ps90(self.control_unit_id, axis)
            if com or isinstance(res, bool) or not isinstance(res, Real) or not isfinite(res):
                error = f"Could not read OWIS axis {axis} position: {com or repr(res)}"
                self.error(error)
                return error
            self._delay_lines_parameters[axis]["position"] = res
            self.info(f"Reading position localy for axis {axis}: {res}", False)
            if sample is not None:
                sample.valid = self._delay_lines_parameters[axis]["state"] == DevState.ON
                sample.position = float(res)
            return 0

    def set_param_axis_local(self, axis: int) -> Union[int, str]:
        return run_synchronously(self._parameter_steps(axis))

    def _parameter_steps(self, axis: int):
        param = self._delay_lines_parameters[axis]
        pitch = param["pitch"]
        revolution = param["revolution"]
        gear_ratio = param["gear_ratio"]
        speed = param["speed"]
        limit_min = param["limit_min"]
        limit_max = param["limit_max"]

        res1, com1 = self._set_stage_attributes_ps90(
            self.control_unit_id, axis, pitch, revolution, gear_ratio
        )
        res2, com2 = self._set_pos_velocity_ps90(self.control_unit_id, axis, speed)
        res_acc, com_acc = self._set_axis_acceleration_local(axis)
        res3, com3 = self._set_limit_min_ps90(self.control_unit_id, axis, limit_min)
        res4, com4 = self._set_limit_max_ps90(self.control_unit_id, axis, limit_max)
        currents_res = yield from self._axis_current_steps(axis)

        if all([res1, res2, res_acc, res3, res4]) and currents_res == 0:
            result = 0
        else:
            result = f"ERROR: {com1}:{com2}:{com_acc}:{com3}:{com4}:{currents_res}"
            self.error(result)
        return result

    def _set_axis_acceleration_local(self, axis: int) -> Tuple[bool, str]:
        param = self._delay_lines_parameters[axis]
        acceleration = param.get("acceleration")
        if acceleration is None:
            return True, "No acceleration override"

        controller = getattr(self.lib, "_controller", None)
        if controller is None:
            # DLL backend path currently has no dedicated acceleration hook here.
            return True, "Acceleration override skipped for DLL backend"

        try:
            acc_value = max(1, int(round(float(acceleration))))
            controller.set_acceleration(axis, acc_value)
            return True, f"Axis {axis} acceleration set to {acc_value}"
        except Exception as e:
            return False, f"Axis {axis} acceleration set failed: {e}"

    def _amps_to_percent(self, axis: int, amps: float) -> int:
        """Convert current in Amps to DLL percent value.

        Values > 10 are assumed to already be percent (legacy format).
        Low current level (0): max 2.4 A = 100%.
        High current level (1): max 5.45 A, capped at 66% = 3.6 A.

        If the requested current exceeds the low-level range and
        *allow_high_current_level* is set, the level is switched to high
        automatically (matching the TCP adapter behaviour).
        """
        v = abs(float(amps))
        if v > 10.0:
            # Legacy / already-percent value
            return max(0, min(100, int(round(v))))

        # Determine current level from controller
        level_res, _ = self._get_current_level_ps90(self.control_unit_id, axis)
        level = level_res if level_res in (0, 1) else 0

        allow_high = bool(getattr(self, "allow_high_current_level", False))
        if allow_high and v > 2.4 and level == 0:
            res_set, _ = self._set_current_level_ps90(
                self.control_unit_id, axis, 1
            )
            if res_set:
                level = 1
                self.info(
                    f"Axis {axis}: switched to high current level for {v:.2f} A",
                    True,
                )

        if level == 0:
            pct = int(round((v / 2.4) * 100.0))
            return max(0, min(100, pct))

        pct = int(round((v / 5.45) * 100.0))
        return max(0, min(66, pct))

    def _axis_current_steps(self, axis: int):
        if (
            self._is_tcp_backend_active()
            and bool(getattr(self, "ovis_tcp_strict_init_profile", True))
            and hasattr(self.lib, "current_profile_steps")
        ):
            ok, comment = yield from self.lib.current_profile_steps(axis)
            if ok:
                return 0
            return (
                f"ERROR: Device {self.device_name} could not apply OVIS TCP current "
                f"profile for axis {axis}: {comment}"
            )

        param = self._delay_lines_parameters[axis]
        drive_current = float(param["drive_current"])
        hold_current = float(param["hold_current"])

        drive_pct = self._amps_to_percent(axis, drive_current)
        hold_pct = self._amps_to_percent(axis, hold_current)
        self.info(
            f"Axis {axis} currents: drive={drive_current}A -> {drive_pct}%, "
            f"hold={hold_current}A -> {hold_pct}%",
            True,
        )

        res_drive, com_drive = self._set_drive_current_ex_ps90(
            self.control_unit_id, axis, drive_pct
        )
        res_hold, com_hold = self._set_hold_current_ex_ps90(
            self.control_unit_id, axis, hold_pct
        )
        if res_drive and res_hold:
            return 0

        return (
            f"ERROR: Device {self.device_name} could not apply currents for axis {axis}: "
            f"drive={drive_current}A={drive_pct}% ({com_drive}), "
            f"hold={hold_current}A={hold_pct}% ({com_hold})"
        )

    def _axis_state_name(self, state) -> str:
        names = {
            DevState.ON: "ON",
            DevState.OFF: "OFF",
            DevState.INIT: "INIT",
            DevState.STANDBY: "STANDBY",
            DevState.FAULT: "FAULT",
            DevState.MOVING: "MOVING",
            DevState.RUNNING: "RUNNING",
        }
        return names.get(state, str(state))

    def _refresh_axis_state(self, axis: int):
        res = self.get_status_axis_local(axis)
        if res != 0:
            return None
        return self._delay_lines_parameters[axis]["state"]

    def _ensure_axis_ready_for_motion(self, axis: int, force_reinit: bool = False) -> Union[int, str]:
        state = self._refresh_axis_state(axis)
        if state is None:
            return f"ERROR: Device {self.device_name} could not read state for axis {axis}."

        if state == DevState.ON and not force_reinit:
            return 0

        if not force_reinit:
            turn_on_res = self.turn_on_axis_local(axis)
            if turn_on_res == 0:
                sleep(0.05)
                state = self._refresh_axis_state(axis)
                if state == DevState.ON:
                    return 0

        self.info(
            f"{self.device_name} axis {axis} is not ready for motion "
            f"(state={self._axis_state_name(state)}), reinitializing axis.",
            True,
        )
        init_res = self.init_axis_local(axis)
        if init_res != 0:
            return (
                f"ERROR: Device {self.device_name} axis {axis} reinit failed: "
                f"{init_res}"
            )

        turn_on_res = self.turn_on_axis_local(axis)
        if turn_on_res != 0:
            return (
                f"ERROR: Device {self.device_name} axis {axis} could not be turned on "
                f"after reinit: {turn_on_res}"
            )

        sleep(0.05)
        state = self._refresh_axis_state(axis)
        if state != DevState.ON:
            return (
                f"ERROR: Device {self.device_name} axis {axis} is still "
                f"{self._axis_state_name(state)} after reinit."
            )
        return 0

    def turn_on_axis_local(self, axis: int) -> Union[int, str]:
        with track_axis_update(self, axis) as update:
            res, comments = self._motor_on_ps90(self.control_unit_id, axis)
            if update is not None:
                update.superseded = bool(res)
        if not res:
            result = f"ERROR: Device {self.device_name} turn_on_axis for axis {axis} func did NOT work {comments}."
            self.error(result)
        else:
            sleep(0.05)
            axis_state = self._refresh_axis_state(axis)
            if axis_state == DevState.ON:
                result = 0
            else:
                result = (
                    f"ERROR: Device {self.device_name} axis {axis} turn_on did not "
                    f"reach ON state (state={self._axis_state_name(axis_state)})."
                )
                self.error(result)
        return result

    def turn_off_axis_local(self, axis: int) -> Union[int, str]:
        with track_axis_update(self, axis) as update:
            res, comments = self._motor_off_ps90(self.control_unit_id, axis)
            if update is not None:
                update.superseded = bool(res) or (
                    isinstance(comments, str) and "wrong state" in comments.lower()
                )
        if not res:
            # OWIS may report "axis is in wrong state" when it's already effectively off.
            if isinstance(comments, str) and "wrong state" in comments.lower():
                self._delay_lines_parameters[axis]["state"] = DevState.OFF
                result = 0
            else:
                result = f"ERROR: Device {self.device_name} turn_off_axis for axis {axis} func did NOT work {comments}."
                self.error(result)
        else:
            self._delay_lines_parameters[axis]["state"] = DevState.OFF
            result = 0
        return result

    def move_axis_local(self, args) -> Union[int, str]:
        axis, position = int(args[0]), args[1]
        # Admission in the base command precedes this call. A health poll can
        # invalidate the controller before we claim the transport here.
        with self._get_lifecycle_lock():
            if self.get_state() != DevState.ON or (
                self._is_tcp_backend_active() and _transport(self) is None
            ):
                return f"ERROR: {MOTION_NOT_DISPATCHED}: axis {axis} controller unavailable."
            move = MoveToken(self, axis)
        result = submit_move(move, position)
        if result != 0:
            return result
        self.info(f"Device {self.device_name} axis {axis} started moving to {position}.", True)
        with self._get_lifecycle_lock():
            if move.current() and not self._keep_motor_powered(axis):
                try:
                    worker = Thread(target=self.follow_after_moving, args=(axis,), daemon=True)
                    move.session[axis] = Follow(
                        worker, move.operation_id, self._delay_lines_parameters[axis], move.transport,
                        tcp_ready=(
                            self.lib.axis_ready_for_follow(axis)
                            if self._is_tcp_backend_active() else None
                        ),
                    )
                    worker.start()
                except Exception as error:
                    move.session.pop(axis, None)
                    self.error(
                        f"Axis {axis} move accepted but follow timer could not start: "
                        f"{error}. Motor state unchanged."
                    )
        return 0

    def follow_after_moving(self, axis, wait=1.0, stable_needed=5, eps=1e-4, max_wait_s=180.0):
        with self._get_lifecycle_lock():
            owner = self.follow.get(axis)
            if owner is None or owner.worker is not current_thread():
                return
        try:
            for _ in range(max(1, int(max_wait_s / wait))):
                sleep(wait)
                with self._get_lifecycle_lock():
                    # move_axis claims the next operation under this same lock
                    # before releasing it for the first hardware call.
                    if (
                        self.follow.get(axis) is not owner
                        or getattr(self, "_axis_motion_operation_ids", {}).get(axis) != owner.operation_id
                        or self._delay_lines_parameters.get(axis) is not owner.parameters
                        or _transport(self) is not owner.transport
                        or self._device_id_internal == -1
                    ):
                        return
                    ready = owner.ready
                    owner.ready = False
                    if (
                        owner.pending
                        or (owner.tcp_ready is not None and not ready)
                        or self.get_state() != DevState.ON
                        or owner.parameters["state"] != DevState.ON
                        or axis in getattr(self, "_axis_stop_in_progress", {})
                    ):
                        owner.window.reset()
                    elif owner.window.advance(eps) >= stable_needed:
                        if not self._keep_motor_powered(axis):
                            self.turn_off_axis(axis)
                        return
            with self._get_lifecycle_lock():
                if self.follow.get(axis) is owner:
                    self.info(
                        f"follow_after_moving timeout for axis {axis}, leaving motor state unchanged.",
                        True,
                    )
        finally:
            with self._get_lifecycle_lock():
                if self.follow.get(axis) is owner:
                    self.follow.pop(axis)

    def stop_axis_local(self, axis: int) -> Union[int, str]:
        setup = getattr(self, "_automatic_setup", None)
        if setup is not None:
            # Even an unconfirmed Stop must prevent later automatic motor writes.
            setup.cancelled = True
        if self.get_state() == DevState.FAULT and (
            _transport(self) is None or getattr(self, "_device_id_internal", -1) == -1
        ):
            return f"ERROR: Cannot stop axis {axis}: no live PS90 connection."
        # No pre-stop sample can confirm the result of this request.
        with track_axis_update(self, axis):
            res, comments = self._stop_axis_ps90(self.control_unit_id, axis)
        if not res:
            result = (
                f"ERROR: Device {self.device_name} stop_axis axis {axis} "
                f"did NOT work {comments}."
            )
            self.error(result)
        else:
            result = 0
        return result

    def define_position_axis_local(self, args) -> Union[int, str]:
        axis = int(args[0])
        pos = float(args[1])
        with track_axis_update(self, axis):
            res, comments = self._set_position_ex_ps90(self.control_unit_id, axis, pos)
        if not res:
            result = (
                f"ERROR: Device {self.device_name} define_pos axis {axis} "
                f"did NOT work {comments}."
            )
            self.error(result)
        else:
            result = 0
        return result

    # Hardware controller functions
    # Be aware that OWIS PS90 counts axis from 1, not from 0!!!


def main(device_name=None):
    sys.argv.append(device_name)
    DS_OWIS_PS90.run_server()


if __name__ == "__main__":
    DS_OWIS_PS90.run_server()
