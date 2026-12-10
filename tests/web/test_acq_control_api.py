"""All Tango and network boundaries are fake; no live equipment commands."""
import importlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, local
from types import SimpleNamespace

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
api = importlib.import_module("acq_control_api")
ROOT = "/api/elyse/acquisition/control"


def request_command(**changes):
    value = dict(command_id="b" * 32, session_id="a" * 32, expected_revision=7,
                 operation="modulator.general.start", operator_confirmed=True, value=None)
    value.update(changes)
    return value


def view_fixture():
    return dict(source="xp_python_acquisition_control", bridge_age_seconds=.1, bridge_error="",
                quality="FRESH", commands_enabled=True, source_current=True,
                runtime=dict(server_variant="acquisition_control_vnext", runtime_protocol_version=2,
                    control_policy_version=2,
                    auto_initialize=False, remote_initialization_enabled=False, remote_setpoints_enabled=True,
                    state="RUNNING", session_id="a" * 32, build_id="d" * 64, state_revision=7,
                    startup_phase="NOT_STARTED", age_seconds=.1,
                    telemetry_delivery=dict(source_mode="PYTHON_NATIVE"),
                    control=dict(protocol_version=1, enabled=True, lease="do-not-disclose",
                        capabilities={name: dict(enabled=name != "cooling.stop", reason="" if name != "cooling.stop" else "COOLDOWN")
                                      for name in api.OPERATIONS}, results=[]),
                    latest=dict(source="python_daqmx_acquisition", simulated=False,
                        banks={"C1_NI6071E_AI": dict(values=[1.] * 64, legacy_scaled_values=[123.] * 64),
                               "C3_DIO96_DI": dict(values=[False] * 56)})))


@pytest.fixture
def setup_api(monkeypatch, tmp_path):
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "false")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "false")
    app = Flask(__name__)
    app.config.update(TESTING=True, JWT_SECRET_KEY="test-only-ACQ-command-secret-0000000000",
                      ELYSE_COMMAND_BACKEND="PYTHON_NATIVE",
                      ELYSE_CONTROL_STATE_DB=str(tmp_path / "commands.sqlite3"), ELYSE_ACQUISITION_SOURCE="xp_control")
    JWTManager(app)
    app.register_blueprint(api.api)
    with app.app_context():
        token = create_access_token(identity="operator-test")
    view, calls = view_fixture(), []
    class Proxy:
        fail = False
        def set_timeout_millis(self, timeout): pass
        def read_attribute(self, name):
            calls.append(("read", name))
            return SimpleNamespace(has_failed=False, value=json.dumps(view))
        def command_inout(self, name, body):
            calls.append(("command", name, json.loads(body)))
            if self.fail: raise TimeoutError("test-only lost reply")
            command = json.loads(body)
            return json.dumps(dict(command_id=command["command_id"], session_id=command["session_id"],
                operation=command["operation"], outcome="QUEUED", hardware_acknowledged=False))
    proxy = Proxy()
    monkeypatch.setattr(api, 'authorize_runtime_operation', lambda *args, **kwargs: True)
    def factory(device):
        assert device == api.DEVICE
        return proxy
    monkeypatch.setattr(api.tango_gateway, "create_device_proxy", factory)
    return app, app.test_client(), {"Authorization": "Bearer " + token}, view, calls, proxy


def post(setup, command=None, auth=True):
    app, client, headers, view, calls, proxy = setup
    return client.post(ROOT + "/commands", json=command or request_command(), headers=headers if auth else {})


def writes(setup):
    return [call for call in setup[4] if call[0] == "command"]


def test_supervision_vi_backend_preserves_approval_and_dispatch_fence(setup_api, monkeypatch, tmp_path):
    app, client, _, _, calls, _ = setup_api
    read_key, command_key = tmp_path / "read.key", tmp_path / "command.key"
    read_key.write_bytes(b"r" * 32)
    command_key.write_bytes(b"c" * 32)
    local_key = tmp_path / "local.key"
    local_key.write_bytes(b"k" * 64)
    origin = "http://127.0.0.1:5000"
    lab_origin = "http://10.20.30.202:5000"
    app.config.update(JWT_TOKEN_LOCATION=["cookies"], JWT_COOKIE_CSRF_PROTECT=False)
    app.config.update(ELYSE_COMMAND_BACKEND="LABVIEW_VI",
                      ELYSE_SUPERVISION_VI_READ_KEY_FILE=str(read_key),
                      ELYSE_SUPERVISION_VI_COMMAND_KEY_FILE=str(command_key),
                      ELYSE_SUPERVISION_VI_REMOTE_ORIGIN=lab_origin,
                      ELYSE_SUPERVISION_VI_LAB_NETWORK="10.20.30.0/24",
                      ACQ_LOCAL_CONSOLE_ENABLED=True, ACQ_LOCAL_CONSOLE_ORIGIN=origin,
                      ACQ_LOCAL_CONSOLE_KEY_FILE=str(local_key),
                      ACQ_LOCAL_CONSOLE_DB_FILE=str(tmp_path / "approvals.sqlite3"))
    operation = "ht_voltage.decrease"
    runtime = dict(session_id="a" * 32, state_revision=7, build_id="d" * 64, state="VI_BRIDGE_READY",
                   control=dict(enabled=True, capabilities={operation: dict(enabled=True, reason="")},
                                results=[]))
    dispatched = []

    class Bridge:
        def __init__(self, read, command):
            assert (read, command) == (b"r" * 32, b"c" * 32)

        def read(self):
            return runtime

        def submit(self, request, observed_runtime):
            assert observed_runtime is runtime
            dispatched.append(request)
            return dict(command_id=request["command_id"], session_id=request["session_id"],
                        operation=request["operation"], outcome="DISPATCHED", hardware_acknowledged=False)

    monkeypatch.setattr(api, "SupervisionVICommandClient", Bridge)
    local = dict(base_url=origin, headers={"Origin": origin})
    lab = dict(base_url=lab_origin, headers={"Origin": lab_origin},
               environ_overrides={"REMOTE_ADDR": "10.20.30.99"})

    def login(user, url=origin, **claims):
        with app.app_context():
            token = create_access_token(identity=user, additional_claims=claims)
        client.set_cookie("access_token_cookie", token, domain=url.split("//")[1].split(":")[0])

    visible = client.get(ROOT, **local).json
    assert visible["source_mode"] == "LABVIEW_VI"
    assert visible["execution_allowed"] is False
    assert visible["supervision_access"] == {"available": True, "unlocked": False}
    assert visible["topology"]["telemetry_and_commands_same_device"] is False
    command = request_command(operation=operation)
    assert client.post(ROOT + "/commands", json=command, **local).json["receipt"]["dispatch_attempted"] is False
    assert client.post(ROOT + "/approvals", json=command, **local).status_code == 403
    for user in ("elyse", "zjiang"):
        login(user, roles=["admin"])
        visible = client.get(ROOT, **local).json
        assert visible["execution_allowed"] is False
        assert visible["capabilities"][operation]["reason"] == "SUPERVISION_OPERATOR_REQUIRED"
        assert client.post(ROOT + "/approvals", json=command, **local).status_code == 403
        assert client.post(ROOT + "/commands", json=command, **local).status_code == 403

    login("saldenisov", password_change_required=True)
    assert client.get(ROOT, **local).json["execution_allowed"] is False
    assert client.post(ROOT + "/approvals", json=command, **local).status_code == 403
    login("saldenisov", lab_origin)
    assert client.get(ROOT, **lab).json["execution_allowed"] is True
    assert client.post(ROOT + "/approvals", json=command, **lab).status_code == 200
    wrong_origin = {**lab, "headers": {"Origin": "http://10.20.30.99:5000"}}
    assert client.post(ROOT + "/approvals", json=command, **wrong_origin).status_code == 403

    for user in ("admin", "saldenisov", "jplarbre"):
        login(user)
        visible = client.get(ROOT, **local).json
        assert visible["execution_allowed"] is True
        assert visible["approval_mode"] == "LOCAL_CONSOLE"
    assert client.post(ROOT + "/supervision/unlock", json={"password": "old-password"}, **local).status_code == 404
    assert client.post(ROOT + "/supervision/lock", **local).status_code == 404
    approval = client.post(ROOT + "/approvals", json=command, **local)
    assert approval.status_code == 200
    login("admin")
    assert client.post(ROOT + "/commands", json=command, base_url=origin, headers={
        "Origin": origin, "X-PYCONLYSE-HARDWARE-APPROVAL": approval.json["nonce"],
    }).status_code == 409
    assert dispatched == []

    def confirmed():
        approval = client.post(ROOT + "/approvals", json=command, **local)
        assert approval.status_code == 200
        return client.post(ROOT + "/commands", json=command, base_url=origin,
                           headers={"Origin": origin, "X-PYCONLYSE-HARDWARE-APPROVAL": approval.json["nonce"]})

    first, again = confirmed(), confirmed()
    assert first.status_code == again.status_code == 200
    assert first.json["receipt"]["outcome"] == "DISPATCHED"
    assert first.json["receipt"]["hardware_acknowledged"] is False
    assert again.json["duplicate"] is True
    assert len(dispatched) == 1
    client.delete_cookie("access_token_cookie", domain="127.0.0.1")
    client.set_cookie("supervision_control", "legacy-cookie", domain="127.0.0.1")
    assert client.get(ROOT, **local).json["supervision_access"]["unlocked"] is False
    assert client.post(ROOT + "/commands", json=command, **local).status_code == 403
    assert calls == []


def test_get_redacts_leases_and_never_sends_commands(setup_api):
    response = setup_api[1].get(ROOT)
    assert response.status_code == 200
    assert response.json["execution_allowed"] is True
    assert "lease" not in response.text
    assert writes(setup_api) == []


def test_live_commands_require_auth_even_in_development(setup_api):
    assert post(setup_api, auth=False).status_code == 401
    assert writes(setup_api) == []
    assert setup_api[4] == []


def test_labview_mode_from_same_device_cannot_authorize_commands(setup_api):
    setup_api[3].clear()
    setup_api[3].update(source="labview_receive_only", commands_enabled=False)
    result = setup_api[1].get(ROOT)
    assert result.status_code == 200
    assert result.json["source_selected"] is False
    assert result.json["execution_allowed"] is False
    assert setup_api[4] == [("read", "runtime_json")]


def test_exact_named_command_and_durable_duplicate_dispatch_once(setup_api):
    first, second = post(setup_api), post(setup_api)
    assert first.status_code == second.status_code == 200
    assert first.json["receipt"]["outcome"] == "QUEUED"
    assert second.json["duplicate"] is True
    assert writes(setup_api) == [("command", "ExecuteCommand", request_command())]
    assert post(setup_api, request_command(operation="prema.start")).status_code == 409
    assert len(writes(setup_api)) == 1


@pytest.mark.parametrize("changes", [dict(operator_confirmed=False), dict(operation="raw.write"),
                                    dict(expected_revision=True), dict(value=1), dict(channel=3)])
def test_malformed_commands_never_reach_tango(setup_api, changes):
    assert post(setup_api, request_command(**changes)).status_code == 400
    assert writes(setup_api) == []


@pytest.mark.parametrize("change", ["source", "session", "revision", "disabled", "stale", "legacy"])
def test_changed_or_unavailable_source_blocks_dispatch(setup_api, change):
    app, client, headers, view, calls, proxy = setup_api
    if change == "source": view["source"] = "labview_receive_only"
    if change == "session": view["runtime"]["session_id"] = "c" * 32
    if change == "revision": view["runtime"]["state_revision"] = 8
    if change == "disabled": view["commands_enabled"] = False
    if change == "stale": view["bridge_age_seconds"] = 2
    if change == "legacy": view["source"] = "copied_labview_telemetry"
    assert post(setup_api).status_code == 409
    assert writes(setup_api) == []


def test_unknown_dispatch_is_not_retried_and_survives_new_browser(setup_api):
    setup_api[5].fail = True
    assert post(setup_api).json["receipt"]["outcome"] == "INDETERMINATE"
    assert post(setup_api).json["duplicate"] is True
    assert len(writes(setup_api)) == 1
    assert post(setup_api, request_command(command_id="e" * 32)).status_code == 409
    value = setup_api[0].test_client().get(ROOT).json
    assert value["commands"][0]["outcome"] == "INDETERMINATE"
    assert not value["capabilities"]["chauffage.start"]["enabled"]
    assert value["capabilities"]["modulator.general.stop"]["enabled"]


def test_receipt_changes_only_from_matching_xp_result(setup_api):
    post(setup_api)
    result = dict(request_command(), outcome="COMPLETED", hardware_acknowledged=False)
    setup_api[3]["runtime"]["control"]["results"] = [dict(result, operation="prema.start")]
    assert setup_api[1].get(ROOT).json["commands"][0]["outcome"] == "QUEUED"
    setup_api[3]["runtime"]["control"]["results"] = [result]
    value = setup_api[1].get(ROOT).json["commands"][0]
    assert value["outcome"] == "COMPLETED"
    assert value["hardware_acknowledged"] is False


def test_delayed_progress_does_not_replace_completed_receipt(setup_api):
    post(setup_api)
    control = setup_api[3]["runtime"]["control"]
    receipt = dict(request_command(), hardware_acknowledged=False)
    for outcome in ("COMPLETED", "QUEUED", "FAILED"):
        control["results"] = [dict(receipt, outcome=outcome)]
        stored = setup_api[1].get(ROOT).json["commands"][0]
        assert stored["outcome"] == "COMPLETED"
    assert stored["receipt_conflict"]["outcome"] == "FAILED"
    assert len(writes(setup_api)) == 1


def test_post_returns_stronger_receipt_already_seen_by_poller(setup_api, monkeypatch):
    app, _, _, view, _, proxy = setup_api
    dispatch = proxy.command_inout

    def delayed_reply(name, body):
        response = dispatch(name, body)
        view["runtime"]["control"]["results"] = [
            dict(request_command(), outcome="COMPLETED", hardware_acknowledged=False)
        ]
        assert app.test_client().get(ROOT).json["commands"][0]["outcome"] == "COMPLETED"
        return response

    monkeypatch.setattr(proxy, "command_inout", delayed_reply)
    assert post(setup_api).json["receipt"]["outcome"] == "COMPLETED"
    assert post(setup_api).json["receipt"]["outcome"] == "COMPLETED"
    assert len(writes(setup_api)) == 1


def test_matching_receipt_can_resolve_unknown_after_browser_restart(setup_api):
    app, _, _, view, _, proxy = setup_api
    proxy.fail = True
    assert post(setup_api).json["receipt"]["outcome"] == "INDETERMINATE"
    runtime = view["runtime"]
    receipt = dict(request_command(), outcome="REJECTED", hardware_acknowledged=False,
                   dispatch_attempted=False, error="Wrong mode")
    runtime["session_id"] = "c" * 32
    runtime["control"]["results"] = [dict(receipt, session_id=runtime["session_id"])]
    client = app.test_client()
    assert client.get(ROOT).json["commands"][0]["outcome"] == "INDETERMINATE"
    runtime["session_id"] = receipt["session_id"]
    runtime["control"]["results"] = [receipt]
    stored = client.get(ROOT).json["commands"][0]
    assert stored["outcome"] == "REJECTED" and stored["dispatch_attempted"] is False
    assert len(writes(setup_api)) == 1


def test_concurrent_pollers_cannot_regress_the_journal(setup_api, monkeypatch):
    post(setup_api)
    app = setup_api[0]
    request_state = local()
    barrier = Barrier(2, timeout=5)

    def read_view(**_):
        view = view_fixture()
        view["runtime"]["control"]["results"] = [
            dict(request_command(), outcome=request_state.outcome, hardware_acknowledged=False)
        ]
        barrier.wait()
        return None, view

    def poll(outcome):
        request_state.outcome = outcome
        response = app.test_client().get(ROOT)
        assert response.status_code == 200
        return response.json["commands"][0]["outcome"]

    with monkeypatch.context() as patch:
        patch.setattr(api, "read_view", read_view)
        with ThreadPoolExecutor(2) as pool:
            assert list(pool.map(poll, ("COMPLETED", "EXECUTING")))[0] == "COMPLETED"
    assert app.test_client().get(ROOT).json["commands"][0]["outcome"] == "COMPLETED"
    assert len(writes(setup_api)) == 1


def test_control_and_telemetry_use_same_device_without_second_projection(setup_api):
    assert api.DEVICE == "tango://10.20.30.202:10000/elyse/acquisition/telemetry"
    assert setup_api[1].get(ROOT).status_code == 200
    assert setup_api[4] == [("read", "runtime_json")]


def test_selected_python_telemetry_never_falls_back_to_labview(setup_api, monkeypatch):
    telemetry = importlib.import_module("acq_telemetry_api")
    setup_api[0].register_blueprint(telemetry.acq_telemetry_api)
    calls = []
    def unavailable(device):
        calls.append(device)
        raise RuntimeError("test missing Python facade")
    monkeypatch.setattr(api.tango_gateway, "create_device_proxy", unavailable)
    response = setup_api[1].get("/api/elyse/acquisition/telemetry")
    assert response.status_code == 503
    assert calls == [api.DEVICE]
