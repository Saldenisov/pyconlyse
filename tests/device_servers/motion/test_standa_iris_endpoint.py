import ctypes
from types import SimpleNamespace

import pytest

from DeviceServers.motion.standa.iris_endpoint import seek_right_iris_endpoint


def drive(*, physical_stop=True, trips_at=None):
    position = [100.]
    commands = []

    class Settings(ctypes.Structure):
        _fields_ = [(name, ctypes.c_int) for name in ('EngineType', 'BorderFlags')]

    class Status(ctypes.Structure):
        _fields_ = [(name, ctypes.c_int) for name in ('MoveSts', 'MvCmdSts', 'CurPosition', 'uCurPosition', 'GPIOFlags')]

    def native_settings(_handle, target):
        target._obj.EngineType = 1
        target._obj.BorderFlags = 4 if physical_stop else 5
        return 0

    def native_status(_handle, target):
        target._obj.CurPosition = int(position[0])
        target._obj.GPIOFlags = int(trips_at is not None and position[0] == trips_at)
        return 0

    def move(_handle, target, _microsteps):
        commands.append(target)
        position[0] = min(target, trips_at) if trips_at is not None else target
        return 0

    api = SimpleNamespace(lib=SimpleNamespace(get_status=native_status, get_entype_settings=native_settings,
        get_edges_settings=native_settings, command_move=move), status_t=Status,
        entype_settings_t=Settings, EngineType=SimpleNamespace(ENGINE_TYPE_DC=1),
        edges_settings_t=Settings,
        BorderFlags=SimpleNamespace(BORDER_IS_ENCODER=1, BORDER_STOP_RIGHT=4),
        MoveState=SimpleNamespace(MOVE_STATE_MOVING=1), GPIOFlags=SimpleNamespace(STATE_RIGHT_EDGE=1, STATE_LEFT_EDGE=2))
    return api, commands


@pytest.mark.parametrize(('trips_at', 'confirmed', 'commands'), [
    (102., True, [105]),
    (None, False, [105, 100]),
])
def test_finite_iris_seek(trips_at, confirmed, commands):
    api, issued = drive(trips_at=trips_at)
    assert seek_right_iris_endpoint(api, lambda fn, *args: fn(*args), 1, 1., pause=lambda _: None) is confirmed
    assert issued == commands


def test_iris_seek_requires_physical_right_stop():
    api, issued = drive(physical_stop=False)
    with pytest.raises(ValueError, match='physical switch'):
        seek_right_iris_endpoint(api, lambda fn, *args: fn(*args), 1, 1.)
    assert issued == []
