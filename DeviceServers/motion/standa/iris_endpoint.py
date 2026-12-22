"""Finite right-limit seek using an enabled physical XIMC end switch."""

import ctypes
from math import isfinite
from time import monotonic, sleep


class IrisStopUnverified(RuntimeError):
    """The drive could not verify it stopped after a failed seek."""


def read_native(call, function, handle, structure):
    value = structure()
    if call(function, handle, ctypes.byref(value)) != 0:
        raise RuntimeError(f"XIMC {getattr(function, '__name__', 'read')} failed")
    return value


def iris_drive_profile(ximc, call, handle):
    kind = read_native(call, ximc.lib.get_entype_settings, handle, ximc.entype_settings_t)
    edges = read_native(call, ximc.lib.get_edges_settings, handle, ximc.edges_settings_t)
    motor_type = next((name.removeprefix('ENGINE_TYPE_') for name in dir(ximc.EngineType)
                       if name.startswith('ENGINE_TYPE_') and getattr(ximc.EngineType, name) == kind.EngineType),
                      str(kind.EngineType))
    return {
        'motor_type': motor_type,
        'physical_limit_mode': not bool(edges.BorderFlags & ximc.BorderFlags.BORDER_IS_ENCODER),
        'right_stop_enabled': bool(edges.BorderFlags & ximc.BorderFlags.BORDER_STOP_RIGHT),
    }


def seek_right_iris_endpoint(ximc, call, handle, conversion, *, timeout_s=4.,
                            clock=monotonic, pause=sleep):
    """Seek by at most five points of iris travel, leaving its counter untouched."""
    lib = ximc.lib
    if not isfinite(conversion) or conversion <= 0.:
        raise ValueError('Iris position conversion must be positive')

    def observe():
        status = read_native(call, lib.get_status, handle, ximc.status_t)
        moving = bool(status.MoveSts & ximc.MoveState.MOVE_STATE_MOVING or status.MvCmdSts & 0x80)
        edge = status.GPIOFlags & (ximc.GPIOFlags.STATE_RIGHT_EDGE | ximc.GPIOFlags.STATE_LEFT_EDGE)
        position = (status.CurPosition * 256 + status.uCurPosition) / 256
        return moving, edge, position

    right = ximc.GPIOFlags.STATE_RIGHT_EDGE
    moving, edge, start = observe()
    if moving or edge not in (0, right):
        raise ValueError('Iris must be stationary with an unambiguous limit state')
    if edge == right:
        return True
    if not 95. <= start / conversion <= 100.05:
        raise ValueError('Iris must be within its full-open calibration interval')
    profile = iris_drive_profile(ximc, call, handle)
    if not (profile['physical_limit_mode'] and profile['right_stop_enabled']):
        raise ValueError('XIMC right border must use the physical switch with hardware stop enabled')
    def move_to(position):
        target, microsteps = divmod(round(position * 256), 256)
        if call(lib.command_move, handle, target, microsteps) != 0:
            raise RuntimeError('XIMC rejected the bounded iris move')
        deadline = clock() + timeout_s
        while clock() < deadline:
            pause(.05)
            moving, edge, actual = observe()
            if not moving:
                # Require the stopped state to persist beyond the USB command acknowledgement.
                pause(.05)
                moving, edge, actual = observe()
                if not moving:
                    return edge, actual
        raise TimeoutError('Iris limit seek did not settle')

    try:
        edge, actual = move_to(start + 5. * conversion)
        if edge == right:
            return True
        if abs(actual - start) > .05 * conversion:
            _edge, actual = move_to(start)
            if abs(actual - start) > .05 * conversion:
                raise RuntimeError('Iris failed to return to its starting position')
        return False
    except Exception:
        try:
            if call(lib.command_stop, handle) != 0:
                raise RuntimeError('XIMC rejected Stop')
            pause(.05)
            if observe()[0]:
                raise RuntimeError('XIMC still reports moving')
        except Exception as stop_error:
            raise IrisStopUnverified('Iris stop could not be verified') from stop_error
        raise
