"""Offline polling and activation boundaries for the OWIS aggregator."""

from types import SimpleNamespace

import pytest


@pytest.fixture
def rig(monkeypatch):
    from DeviceServers.motion.owis import aggregator_backends
    from DeviceServers.motion.owis.DS_OWIS_Aggregator import DS_OWIS_Aggregator
    from tango import DevState

    device = object.__new__(DS_OWIS_Aggregator)
    device.set_state(DevState.ON)
    device.info = device.error = lambda *_: None
    device.send_state_archive = device.fix_state = lambda: None
    device._power_dependency_allows_hardware_operation = lambda **_: True
    device.backend_three_axes_device = "three"
    device.backend_fourth_axis_device = "four"
    device.recovery_connect_attempts = 1
    device._backend_connections = aggregator_backends.AggregatorBackendConnections(
        device
    )
    device._delay_lines_parameters = {
        axis: dict(state=DevState.ON, position=99.0) for axis in (1, 2, 3, 4)
    }
    states = dict(three=DevState.ON, four=DevState.ON)
    commands, probes = [], []

    def proxy(kind):
        def state():
            probes.append(kind)
            return states[kind]

        def command(name, axis=None):
            commands.append((kind, name, axis))
            if name == "ensure_on":
                states[kind] = DevState.ON
            elif name == "get_status_axis":
                return DevState.ON
            elif name == "read_position_axis":
                return float(axis)
            else:
                return 0

        return SimpleNamespace(
            set_timeout_millis=lambda _: None,
            ping=lambda: None,
            state=state,
            command_inout=command,
        )

    monkeypatch.setattr(aggregator_backends, "DeviceProxy", proxy)
    return device, DevState, states, commands, probes


@pytest.mark.parametrize("kind", ["three", "four"])
def test_standby_defers_axis_poll_until_both_backends_are_readable(rig, kind):
    device, state, states, commands, probes = rig
    states[kind] = state.STANDBY
    device.get_controller_status()
    assert commands == []
    assert probes == ["three", "four"]
    assert device.get_state() == state.STANDBY
    assert device._hardware_connection_state == "CONNECTED"
    with pytest.raises(RuntimeError, match="read denied"):
        device.read_position_axis(1)
    assert device.stop_axis(4) == "0"
    assert commands == [("four", "stop_axis", 4)]

    states[kind] = state.ON
    device.get_controller_status()
    assert device.get_state() == state.ON
    assert device._hardware_connection_state == "READY"
    assert [
        params["position"] for params in device._delay_lines_parameters.values()
    ] == [1.0, 2.0, 3.0, 4.0]
    assert len(commands) == 9


def test_restart_after_axis_status_skips_position_and_remaining_axes(rig):
    device, state, states, commands, _ = rig
    assert device._backend_connections.refresh()
    proxy = device._backend_connections._backend_proxies["three"]
    command = proxy.command_inout

    def restarting(name, axis):
        result = command(name, axis)
        states["three"] = state.STANDBY
        return result

    proxy.command_inout = restarting
    device.get_controller_status()
    assert commands == [("three", "get_status_axis", 1)]
    assert device.get_state() == state.STANDBY


def test_init_keeps_reconnect_delay_and_never_activates(rig):
    device, state, states, commands, probes = rig
    states["three"] = state.INIT
    assert device.get_controller_status_local() != 0
    assert device.get_state() == state.FAULT
    assert device.get_controller_status_local() != 0
    assert probes == ["three", "four"]
    assert commands == []


def test_explicit_ensure_on_activates_cached_standby_once(rig):
    device, state, states, commands, _ = rig
    states["three"] = state.STANDBY
    device.set_state(state.INIT)
    device.find_device()
    assert commands == []
    device.ensure_on()
    assert commands[0] == ("three", "ensure_on", None)
    assert len(commands) == 9
    assert device.get_state() == state.ON


def test_ensure_on_without_ready_confirmation_never_reads_or_reports_on(rig):
    device, state, states, commands, _ = rig
    states["three"] = state.STANDBY
    device.get_controller_status()
    proxy = device._backend_connections._backend_proxies["three"]
    proxy.command_inout = lambda name, *args: commands.append((name, args))
    assert device.turn_on_local() != 0
    assert commands == [("ensure_on", ())]
    assert device.get_state() == state.STANDBY
    assert device._hardware_connection_state == "CONNECTED"


@pytest.mark.parametrize("activate", [True, False])
def test_failed_readback_cannot_publish_on(rig, activate):
    device, state, _, _, _ = rig
    device.read_position_axis_local = lambda *a, **kw: "readback lost"
    if activate:
        device.set_state(state.STANDBY)
        assert device.turn_on_local() == "readback lost"
    else:
        device.get_controller_status()
    assert device.get_state() == state.FAULT
    assert device._hardware_connection_state != "READY"


def test_health_poll_keeps_state_checks_without_eight_extra_pings(rig):
    device, _, _, commands, probes = rig
    connections = device._backend_connections
    assert connections.refresh()
    pings = []
    for kind, proxy in connections._backend_proxies.items():
        proxy.ping = lambda name=kind: pings.append(name)
    probes.clear()
    device.get_controller_status()
    assert pings == ["three", "four"]
    assert probes == ["three", "four"] + ["three"] * 6 + ["four"] * 2
    assert len(commands) == 8


@pytest.mark.parametrize("cached", [True, False])
def test_lost_activation_ack_allows_only_passive_recovery(rig, monkeypatch, cached):
    from DeviceServers.motion.owis import aggregator_backends

    device, state, states, commands, _ = rig
    states["three"] = state.STANDBY
    factory = aggregator_backends.DeviceProxy

    def proxy(kind):
        backend = factory(kind)
        send = backend.command_inout

        def command(name, *args):
            if name == "ensure_on":
                commands.append((kind, name))
                raise TimeoutError("activation acknowledgement lost")
            return send(name, *args)

        backend.command_inout = command
        return backend

    monkeypatch.setattr(aggregator_backends, "DeviceProxy", proxy)
    device.recovery_connect_attempts = 3
    if cached:
        device.get_controller_status()
    device.set_state(state.STANDBY)
    assert device.turn_on_local() != 0
    assert commands == [("three", "ensure_on")]
    assert device.get_state() != state.ON


def test_activation_does_not_reinitialize_moving_backend(rig):
    device, state, states, commands, _ = rig
    states["three"] = state.MOVING
    device.set_state(state.STANDBY)
    device.turn_on_local()
    assert all(name != "ensure_on" for _, name, _ in commands)


@pytest.mark.parametrize("reply", ["bad", None, True, "FAULT"])
def test_failed_axis_status_cannot_publish_readiness(rig, reply):
    device, state, _, _, _ = rig
    assert device._backend_connections.refresh()
    proxy = device._backend_connections._backend_proxies["three"]
    proxy.command_inout = lambda *_: reply
    device.get_controller_status()
    assert device.get_state() == state.FAULT
    assert device._hardware_connection_state != "READY"
