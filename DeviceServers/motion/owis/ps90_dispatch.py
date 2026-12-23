"""PS90 move submission, independent of automatic power-off and Tango commands."""

from DeviceServers.motion.owis.motion_result import MOTION_NOT_DISPATCHED, MOTION_UNCONFIRMED
from DeviceServers.motion.owis.ps90_tcp_adapter import _PS90TcpAdapter


def transport(device):
    lib = getattr(device, "lib", None)
    if isinstance(lib, _PS90TcpAdapter):
        return lib._controller._socket
    return lib


class MoveToken:
    """Bind the final PGO to the original connection and the base motor's stop sequence."""

    def __init__(self, device, axis):
        self.device = device
        self.axis = axis
        # Construct under the device lifecycle lock.
        self.session = device.follow
        self.session.pop(axis, None)
        self.operation_id = getattr(device, "_axis_motion_operation_ids", {}).get(axis)
        self.stop_token = getattr(device, "_axis_stop_tokens", {}).get(axis, 0)
        self.transport = transport(device)

    def current(self):
        # Also called while the TCP exchange lock is held. Do not acquire the
        # lifecycle lock or issue I/O here. Stop publishes its token before I/O.
        device, axis = self.device, self.axis
        return (
            device.follow is self.session
            and transport(device) is self.transport
            and axis not in getattr(device, "_axis_stop_in_progress", {})
            and getattr(device, "_axis_stop_tokens", {}).get(axis, 0) == self.stop_token
            and getattr(device, "_axis_motion_operation_ids", {}).get(axis) == self.operation_id
            and (self.operation_id is None or
                 getattr(device, "_stopped_axis_motion_operation_ids", {}).get(axis, -1) < self.operation_id)
        )


def submit_move(move, position):
    """Retry a confirmed wrong state only. Unknown dispatch leaves power untouched."""
    device, axis = move.device, move.axis
    label = f"Device {device.device_name} axis {axis}"
    cancelled = f"ERROR: {label}: {MOTION_NOT_DISPATCHED}: stopped or connection changed."
    for retry in (False, True):
        if not move.current():
            return cancelled
        if retry:
            device.info(
                f"{label} reported wrong state on go_target; retrying once after reinit.", True,
            )
            ready = device._ensure_axis_ready_for_motion(axis, force_reinit=True)
        else:
            ready = device._ensure_axis_ready_for_motion(axis)
        if ready != 0:
            return ready
        if not move.current():
            return cancelled
        ok, detail = device._set_target_ex_ps90(device.control_unit_id, axis, position)
        if not ok:
            attempt = " retry" if retry else ""
            error = (f"ERROR: Device {device.device_name} set_target_ex{attempt} to {position} "
                     f"for axis {axis} did NOT work {detail}.")
            device.error(error)
            return error
        if not move.current():
            return cancelled

        ok, detail = device._go_target_ps90(
            device.control_unit_id, axis, before_dispatch=move.current,
        )
        if ok:
            return 0
        if isinstance(detail, str) and detail.startswith((MOTION_UNCONFIRMED, MOTION_NOT_DISPATCHED)):
            error = f"ERROR: {label}: {detail}."
            device.error(error)
            return error
        if not retry and isinstance(detail, str) and "wrong state" in detail.lower():
            continue
        if move.current() and not device._keep_motor_powered(axis):
            device.turn_off_axis(axis)
        error = f"ERROR: {label} did NOT start moving: {detail}."
        device.error(error)
        return error
