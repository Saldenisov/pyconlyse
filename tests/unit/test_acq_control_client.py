"""No network: reject old/unqualified command-capable XP releases."""
import copy
from types import SimpleNamespace
import pytest
from DeviceServers.control.elyse_acq.control_client import ControlBridge, ControlClient, INPUT_BANKS
from tests.web.test_acq_control_api import view_fixture, request_command


@pytest.mark.parametrize("change", ["policy", "capabilities", "operation", "legacy", "initialization"])
def test_old_or_incompatible_runtime_is_not_commanded(change):
    value = view_fixture()["runtime"]
    if change == "policy": value["control_policy_version"] = 1
    if change == "capabilities": value["control"].pop("capabilities")
    if change == "operation": value["control"]["capabilities"]["arbitrary.write"] = dict(enabled=True, reason="")
    if change == "legacy": value["server_variant"] = "old_read_only_server"
    if change == "initialization": value["remote_initialization_enabled"] = True
    client = ControlClient(b"r" * 32, b"w" * 32, enabled=True)
    calls = []
    def exchange(path, body=None):
        calls.append(path)
        return copy.deepcopy(value)
    client._exchange = exchange
    with pytest.raises(ValueError): client.submit(request_command())
    assert calls == ["/snapshot"]


def test_disabled_facade_cannot_send_a_command():
    client = ControlClient(b"r" * 32, enabled=False)
    client._exchange = lambda *args: pytest.fail("network access from disabled client")
    with pytest.raises(RuntimeError, match="TANGO_COMMANDS_DISABLED"):
        client.submit(request_command())


def test_bridge_tracks_sample_progress_separately_from_authenticated_transport():
    now = [100.]
    value = dict(session_id="a" * 32, build_id="b" * 64, state="RUNNING", state_revision=0,
                 sequence=20, stale=False, age_seconds=.25, latest={
                     "source": "python_daqmx_acquisition", "simulated": False,
                     "banks": {name: dict(kind=kind, device=device, values=[False if kind == "digital_input" else 0.] * size)
                               for name, (kind, device, size) in INPUT_BANKS.items()},
                 })
    bridge = ControlBridge(SimpleNamespace(read=lambda: copy.deepcopy(value), enabled=False), clock=lambda: now[0])
    bridge.poll_once()
    assert bridge.snapshot()["quality"] == "FRESH"
    now[0] += 1.75
    bridge.poll_once()
    frozen = bridge.snapshot()
    assert frozen["quality"] == "STALE" and frozen["runtime"]["latest"] is None
    assert frozen["bridge_age_seconds"] == 0 and frozen["bridge_sample_age_seconds"] == 2.
    value.update(session_id="c" * 32, sequence=0)
    bridge.poll_once()
    assert bridge.snapshot()["quality"] == "FRESH"
    value.update(sequence=1)
    bridge.poll_once()
    value.update(sequence=0)
    bridge.poll_once()
    assert "sequence" in bridge.snapshot()["bridge_error"]
    value.update(session_id="a" * 32, sequence=21)
    bridge.poll_once()
    assert "Retired" in bridge.snapshot()["bridge_error"]
