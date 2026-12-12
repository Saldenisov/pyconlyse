"""Exercise the real facade methods against fake read stores and clients."""
import copy
import importlib
import json
from threading import Event, Thread
from types import SimpleNamespace

import pytest


def intent(operation="modulator.general.start"):
    return json.dumps(dict(command_id="b" * 32, session_id="a" * 32, expected_revision=7,
                           operation=operation, operator_confirmed=True, value=None))


@pytest.fixture
def receiver(monkeypatch, tmp_path):
    import tango.server
    from DeviceServers.control.elyse_acq import control_client

    monkeypatch.setattr(tango.server, "run", lambda *args: None, raising=False)
    monkeypatch.setattr(tango.server.Device, "set_status", lambda self, status: setattr(self, "status", status),
                        raising=False)
    module = importlib.import_module("DeviceServers.control.elyse_acq.DS_AcqTelemetry")
    servers = []

    class FakeListener:
        def __init__(self, address, store, **options):
            assert address[0] == '127.0.0.1'
            assert all(server.closed for server in servers)
            self.closed = False
            self.stop = Event()
            servers.append(self)

        def serve_forever(self, poll_interval):
            self.stop.wait(10)

        def shutdown(self):
            self.stop.set()

        def server_close(self):
            self.closed = True

    monkeypatch.setattr(module, "TelemetrySinkServer", FakeListener)
    key = tmp_path / 'fixture.key'
    key.write_bytes(b'fake-telemetry-key-0123456789012345')
    device = module.DS_AcqTelemetry()
    device.listen_host = '127.0.0.1'
    device.key_file = str(key)
    device.producer_kind_filter = 'unified_acquisition'
    device.commands_enabled = True
    command_key = tmp_path / 'fixture-command.key'
    command_key.write_bytes(b'fake-command-key-012345678901234567')
    device.command_key_file = str(command_key)
    commands = []
    monkeypatch.setattr(control_client.ControlClient, 'submit', lambda *args: commands.append(args))
    return device, servers, control_client, commands


def test_receiver_partial_start_closes_listener_before_two_recovery_cycles(receiver, monkeypatch):
    import tango

    device, servers, control_client, commands = receiver
    start = Thread.start

    def fail_reader(thread):
        if thread.name == 'ACQ-control-telemetry-reader':
            raise RuntimeError('synthetic reader startup failure')
        start(thread)

    with monkeypatch.context() as patch:
        patch.setattr(Thread, 'start', fail_reader)
        device.init_device()
    assert device.get_state() == tango.DevState.FAULT
    assert device.status == 'synthetic reader startup failure'
    assert servers[0].closed and not device._owns_resources()

    def unavailable(_):
        raise TimeoutError('synthetic dependency unavailable')

    monkeypatch.setattr(control_client.ControlClient, 'read', unavailable)
    for _ in range(2):
        device.init_device()
        worker, listener = device._bridge.worker, device._thread
        assert worker.is_alive() and listener.is_alive()
        assert json.loads(device.runtime_json())['commands_enabled'] is False
        assert json.loads(device.telemetry_json())['publications'] == {}
        device.delete_device()
        device.delete_device()
        assert servers[-1].closed and not worker.is_alive() and not listener.is_alive()
    assert len(servers) == 3 and not commands


def test_late_receiver_reader_cannot_republish_or_be_replaced(receiver, monkeypatch):
    import tango

    device, servers, control_client, commands = receiver
    reading, complete = Event(), Event()

    def late_read(_):
        reading.set()
        assert complete.wait(5)
        return {'session_id': 'a' * 32, 'state_revision': 1, 'build_id': 'b' * 64, 'sequence': 1}

    monkeypatch.setattr(control_client.ControlClient, 'read', late_read)
    device.init_device()
    bridge, listener = device._bridge, device._thread
    try:
        assert reading.wait(2)
        with monkeypatch.context() as patch:
            stop = bridge.stop
            patch.setattr(bridge, 'stop', lambda timeout: stop(0))
            device.delete_device()
            assert device.get_state() == tango.DevState.FAULT
            assert 'metadata reader still owned' in device.status
            with pytest.raises(RuntimeError, match='Previous telemetry owner did not exit'):
                device.init_device()
        assert device._bridge is bridge and listener.is_alive()
        assert len(servers) == 1 and not servers[0].closed
        with pytest.raises(RuntimeError, match='TANGO_COMMANDS_DISABLED'):
            device.ExecuteCommand(intent())
        complete.set()
        bridge.worker.join(2)
        assert not bridge.worker.is_alive()
        assert bridge.snapshot()['runtime'] is None
    finally:
        complete.set()
        device.delete_device()
    assert servers[0].closed and not listener.is_alive() and not commands


@pytest.fixture
def facade(monkeypatch):
    import tango.server
    monkeypatch.setattr(tango.server, "run", lambda *args, **kwargs: None, raising=False)
    module = importlib.import_module("DeviceServers.control.elyse_acq.DS_AcqTelemetry")
    device = module.DS_AcqTelemetry()
    device._python_source = True
    device._closing = False
    device.commands_enabled = True
    calls = []
    view = dict(source="xp_python_acquisition_control", commands_enabled=True, quality="FRESH",
                bridge_age_seconds=.1, bridge_error="", runtime=dict(session_id="a" * 32,
                cooling_safety=dict(schema_version=1, active=False)))
    from legacy.xp_acq_control.elyse_agent.native_telemetry import INPUTS
    snapshot = dict(source="python_daqmx_acquisition", publications={
        name:dict(session_id="a" * 32, producer_kind="python_acquisition", stale=False,
                  error=dict(status=False, code=0, source="")) for name in INPUTS})
    device._bridge = SimpleNamespace(snapshot=lambda: copy.deepcopy(view))
    device._store = SimpleNamespace(snapshot=lambda: copy.deepcopy(snapshot))
    device._client = SimpleNamespace(submit=lambda request: calls.append(request) or dict(outcome="QUEUED"))
    return device, view, snapshot, calls


def test_same_device_routes_only_confirmed_current_python_source(facade):
    device, view, snapshot, calls = facade
    assert device._control_view()["commands_enabled"] is True
    assert json.loads(device.telemetry_json())["cooling_safety"]["schema_version"] == 1
    # This request reaches a fake client only, never an HTTP/device boundary.
    assert json.loads(device.ExecuteCommand(intent()))["outcome"] == "QUEUED"
    assert len(calls) == 1


@pytest.mark.parametrize("defect", ["labview", "disabled", "closing", "missing", "stale", "old_boot", "read_error", "metadata_missing"])
def test_no_command_without_matching_current_pushed_telemetry(facade, defect):
    device, view, snapshot, calls = facade
    if defect == "labview": device._python_source = False
    if defect == "disabled": device.commands_enabled = False
    if defect == "closing": device._closing = True
    if defect == "missing": snapshot["publications"] = {}
    if defect == "metadata_missing": view["runtime"] = None
    for packet in snapshot["publications"].values():
        if defect == "stale": packet["stale"] = True
        if defect == "old_boot": packet["session_id"] = "b" * 32
        if defect == "read_error": packet["error"]["status"] = True
    with pytest.raises(RuntimeError, match="TANGO_COMMANDS_DISABLED"):
        device.ExecuteCommand(intent())
    assert calls == []


def test_stale_metadata_does_not_claim_current_owner_cooling_policy(facade):
    device, view, snapshot, calls = facade
    view["bridge_age_seconds"] = 3
    assert json.loads(device.telemetry_json())["cooling_safety"] is None


def test_stale_push_does_not_hide_explicit_stop_when_current_owner_is_authenticated(facade):
    device, view, snapshot, calls = facade
    snapshot["publications"] = {}
    assert not device._control_view()["telemetry_source_current"]
    assert json.loads(device.ExecuteCommand(intent("modulator.general.stop")))["outcome"] == "QUEUED"
    assert len(calls) == 1
    view["bridge_age_seconds"] = 3
    with pytest.raises(RuntimeError, match="TANGO_COMMANDS_DISABLED"):
        device.ExecuteCommand(intent("modulator.general.stop"))


@pytest.mark.parametrize('mode', ['LABVIEW_BRIDGE', 'TRANSITION_OR_FAULT'])
def test_unified_bridge_and_transition_have_no_equipment_command_authority(facade, mode):
    device, view, snapshot, calls = facade
    view['runtime']['telemetry_delivery'] = dict(source_mode=mode)
    assert device._control_view()['commands_enabled'] is False
    with pytest.raises(RuntimeError, match='TANGO_COMMANDS_DISABLED'):
        device.ExecuteCommand(intent('modulator.general.stop'))
    assert not calls
