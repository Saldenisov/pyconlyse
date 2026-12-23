"""Offline command boundaries for PS90 motion through the OWIS aggregator."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest


@pytest.fixture
def route(monkeypatch):
    from tango import DevState

    from DeviceServers.motion.owis import aggregator_backends
    from DeviceServers.motion.owis.DS_OWIS_Aggregator import DS_OWIS_Aggregator

    device = object.__new__(DS_OWIS_Aggregator)
    device.set_state(DevState.FAULT)
    device.info = device.error = lambda *_: None
    device._delay_lines_parameters = {
        axis: dict(state=DevState.FAULT, position=5.0, limit_min=0.0, limit_max=10.0)
        for axis in (3, 4)
    }
    device._backend_connections = aggregator_backends.AggregatorBackendConnections(device)
    device.backend_three_axes_device = "fake/ps90/three"
    device.backend_fourth_axis_device = "fake/ps90/four"
    calls = []

    def proxy(name):
        calls.append(("open", name))

        def command(command_name, argument):
            calls.append((command_name, argument))
            return "0"

        return SimpleNamespace(
            set_timeout_millis=lambda ms: calls.append(("timeout", ms)),
            command_inout=command,
        )

    monkeypatch.setattr(aggregator_backends, "DeviceProxy", proxy)
    return device, DevState, calls


@pytest.mark.parametrize("axis,kind", [(3, "three"), (4, "four")])
def test_fault_stop_uses_only_configured_target_without_promoting_it(route, axis, kind):
    device, state, calls = route
    connections = device._backend_connections
    assert device.move_axis([axis, 5.0]) != "0"
    assert device.stop_axis(axis) == "0"
    assert calls == [
        ("open", f"fake/ps90/{kind}"),
        ("timeout", device.backend_timeout_ms),
        ("stop_axis", axis),
    ]
    assert connections._backend_proxies[kind] is None
    assert not connections._backend_alive[kind]
    assert device.get_state() == state.FAULT
    assert device._delay_lines_parameters[axis]["state"] == state.FAULT
    with pytest.raises(RuntimeError, match="read denied"):
        device.read_position_axis(axis)


def test_fault_stop_never_guesses_an_unknown_or_blank_route(route):
    device, _, calls = route
    device.backend_three_axes_device = " "
    assert device.stop_axis(1) != "0"
    assert device.stop_axis(3) != "0"
    assert calls == []


def test_routed_unconfirmed_move_is_not_replayed_or_replaced_with_cached_target(route):
    device, state, calls = route
    device.set_state(state.ON)
    device._delay_lines_parameters[3]["state"] = state.ON
    message = "PS90 motion unconfirmed: timeout after PGO"

    def command(name, value):
        calls.append((name, value))
        if name == "move_axis":
            return message
        raise TimeoutError("Stop reply lost")

    device._backend_connections._backend_proxies["three"] = SimpleNamespace(
        ping=lambda: calls.append("ping"), state=lambda: state.ON, command_inout=command
    )
    assert device.move_axis([3, 5.0]) == f"backend move_axis failed: {message}"
    assert "Stop reply lost" in device.stop_axis(3)
    assert calls == ["ping", ("move_axis", [3.0, 5.0]), ("stop_axis", 3)]
    assert device._delay_lines_parameters[3]["state"] == state.FAULT


@pytest.mark.parametrize("reply", ["0", "Stop reply lost"])
def test_stop_during_route_resolution_cancels_pending_dispatch(route, reply):
    device, state, calls = route
    device.set_state(state.ON)
    resolving, resume = Event(), Event()

    def ping():
        resolving.set()
        assert resume.wait(3)

    def command(name, value):
        calls.append((name, value))
        return reply

    device._backend_connections._backend_proxies["three"] = SimpleNamespace(
        ping=ping, state=lambda: state.ON, command_inout=command
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        move = pool.submit(device.move_axis, [3, 5.0])
        try:
            assert resolving.wait(3)
            assert reply in device.stop_axis(3)
        finally:
            resume.set()
        assert "not dispatched" in move.result(timeout=3)
    assert calls == [("stop_axis", 3)]


@pytest.mark.parametrize("backend", ["ps90", "aggregator"])
@pytest.mark.parametrize("axis", [1, 2, 3, 4])
def test_position_write_cannot_hide_a_rejected_or_unconfirmed_move(backend, axis):
    from DeviceServers.motion.owis.DS_OWIS_Aggregator import DS_OWIS_Aggregator
    from DeviceServers.motion.owis.DS_OWIS_PS90 import DS_OWIS_PS90

    device = object.__new__(DS_OWIS_PS90 if backend == "ps90" else DS_OWIS_Aggregator)
    calls = []
    replies = iter(["0", "ERROR: PS90 motion unconfirmed: PGO", "axis unavailable"])
    device.move_axis = lambda args: calls.append(args) or next(replies)
    write = getattr(device, f"write_pos{axis}")
    assert write(1.0) is None
    with pytest.raises(RuntimeError, match="PS90 motion unconfirmed"):
        write(2.0)
    with pytest.raises(RuntimeError, match="axis unavailable"):
        write(3.0)
    assert calls == [[axis, 1.0], [axis, 2.0], [axis, 3.0]]
