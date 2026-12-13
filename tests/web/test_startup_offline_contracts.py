"""Startup sequencing, resource ownership and static pages without live services."""

from contextlib import contextmanager
import errno
import importlib
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

from flask import Blueprint, Flask, Response
import pytest


WEB = Path(__file__).resolve().parents[2] / "web"
BACKEND = WEB / "backend"


@pytest.fixture
def launcher(monkeypatch):
    monkeypatch.syspath_prepend(str(WEB))
    return importlib.import_module("start_production")


@pytest.mark.parametrize("setting, value, message", [
    ("JWT_SECRET_KEY", " ", "JWT_SECRET_KEY must be set"),
    ("PYCONLYSE_AUTH_USERS", "", "PYCONLYSE_AUTH_USERS or"),
    ("PYCONLYSE_AUDIT_DB_PATH", "relative.db", "must be absolute"),
])
def test_bad_production_settings_are_rejected(launcher, setting, value, message):
    config = {"JWT_SECRET_KEY": "x" * 32, "PYCONLYSE_AUTH_USERS": "fake"}
    config[setting] = value
    with pytest.raises(RuntimeError, match=message):
        launcher.configure_production_environment(config)


def test_failed_address_lookup_never_allocates_a_socket(launcher, monkeypatch):
    network = Mock(SOCK_STREAM=socket.SOCK_STREAM, gaierror=socket.gaierror)
    network.getaddrinfo.side_effect = socket.gaierror("synthetic resolution failure")
    monkeypatch.setattr(launcher, "socket", network)
    with pytest.raises(RuntimeError, match="cannot be resolved") as failure:
        launcher.preflight_web_port("test.invalid", 4321)
    assert isinstance(failure.value.__cause__, socket.gaierror)
    network.socket.assert_not_called()


def test_bind_failure_closes_probe_and_terminates_preflight(launcher, monkeypatch):
    network = Mock(SOCK_STREAM=socket.SOCK_STREAM, gaierror=socket.gaierror)
    endpoint = (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 4321))
    network.getaddrinfo.return_value = [endpoint, endpoint]
    probe = network.socket.return_value
    probe.bind.side_effect = PermissionError(errno.EACCES, "synthetic refusal")
    monkeypatch.setattr(launcher, "socket", network)
    with pytest.raises(RuntimeError, match="4321 cannot be bound") as failure:
        launcher.preflight_web_port("test.invalid", 4321)
    assert isinstance(failure.value.__cause__, PermissionError)
    network.socket.assert_called_once_with(*endpoint[:3])
    assert probe.method_calls == [call.bind(endpoint[-1]), call.close()]


@pytest.fixture
def startup(monkeypatch, launcher, tmp_path):
    # Restore the runner's directory even if the launcher's own cleanup regresses.
    monkeypatch.chdir(Path.cwd())
    events = Mock()
    server = object()

    @contextmanager
    def monitor():
        events.enter()
        try:
            yield
        finally:
            events.exit()

    monkeypatch.setattr(sys, "path", sys.path.copy())
    settings = {
        "JWT_SECRET_KEY": "x" * 32,
        "PYCONLYSE_AUTH_USERS": "fixture",
        "PYCONLYSE_WEB_HOST": " test.invalid ",
        "PYCONLYSE_WEB_PORT": "4321",
        "PROGRAMDATA": str(tmp_path),
        "TANGO_HOST": "test.invalid:1",
    }
    monkeypatch.setattr(os, "environ", settings)
    monkeypatch.setitem(sys.modules, "auth", SimpleNamespace(configured_users=events.users))
    monkeypatch.setitem(sys.modules, "app", SimpleNamespace(app=server, socketio=events.io))
    monkeypatch.setitem(sys.modules, "device_api", SimpleNamespace(device_snapshot_monitor=monitor))
    network = Mock(SOCK_STREAM=socket.SOCK_STREAM, gaierror=socket.gaierror)
    network.getaddrinfo.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("test.invalid", 4321))]
    network.socket.return_value = events.probe
    monkeypatch.setattr(launcher, "socket", network)
    return events, server, settings


def test_startup_orders_validation_probe_and_monitor_then_propagates_interrupt(launcher, startup, capsys):
    events, server, settings = startup
    original = Path.cwd()
    events.io.run.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        launcher.main()
    assert Path.cwd() == original
    assert settings["PYCONLYSE_ENFORCE_DEVICE_AUTH"] == "true"
    assert events.mock_calls == [
        call.users(required=True), call.probe.bind(("test.invalid", 4321)), call.probe.close(),
        call.enter(), call.io.run(server, debug=False, host="test.invalid", port=4321, use_reloader=False),
        call.exit(),
    ]
    text = capsys.readouterr().out
    assert "Server stopped by user" in text
    assert settings["JWT_SECRET_KEY"] not in text


@pytest.mark.parametrize("failure", ["users", "host", "probe"])
def test_failed_startup_never_enters_monitor(launcher, startup, failure):
    events, _, settings = startup
    original = Path.cwd()
    if failure == "users":
        events.users.side_effect = RuntimeError("no test users")
    elif failure == "host":
        settings["PYCONLYSE_WEB_HOST"] = " "
    else:
        events.probe.bind.side_effect = PermissionError("test refusal")
    with pytest.raises(RuntimeError, match="no test users|must be non-empty|cannot be bound"):
        launcher.main()
    assert Path.cwd() == original
    events.enter.assert_not_called()
    events.io.run.assert_not_called()


@pytest.fixture
def web_module(monkeypatch, tmp_path):
    """Use real Flask routes with no registered devices, storage or listener."""
    config = {"PYCONLYSE_REQUIRE_WEB_LOGIN": "true", "LOCALAPPDATA": str(tmp_path)}
    monkeypatch.setattr(os, "environ", config)
    events = Mock()
    imports = {
        "routes": "routes", "folder_api": "folder_api", "device_api": "device_api",
        "treatment_api": "treatment_api", "skana_api": "skana_api",
        "pump_probe_v0_api": "pump_probe_v0_api", "pump_probe_vd2_api": "pump_probe_vd2_api",
        "auth_account_admin": "web_accounts", "elyse_supervision_api": "elyse_supervision_api",
        "acq_telemetry_api": "acq_telemetry_api", "acq_control_api": "api",
        "supervision_workspace_api": "workspace_api",
    }
    for module, name in imports.items():
        stub = SimpleNamespace(**{name: Blueprint(module, __name__)})
        monkeypatch.setitem(sys.modules, module, stub)
    monkeypatch.setitem(sys.modules, "auth", SimpleNamespace(
        auth=Blueprint("auth", __name__), configured_users=events.users,
        browser_login=events.login, browser_session=events.session,
    ))
    monkeypatch.setitem(sys.modules, "websocket_handler", SimpleNamespace(init_socketio=events.socketio))
    monkeypatch.setitem(sys.modules, "audit_log", SimpleNamespace(install_audit_log=events.audit))
    monkeypatch.setitem(sys.modules, "supervision_camera_setup", SimpleNamespace(
        configure_supervision_camera=events.camera,
    ))
    monkeypatch.syspath_prepend(str(BACKEND))
    # Never read the worktree's environment file.
    env_file = BACKEND.parent / ".env"
    exists = os.path.exists
    with monkeypatch.context() as context:
        context.setattr(os.path, "exists", lambda p: False if p == str(env_file) else exists(p))
        spec = importlib.util.spec_from_file_location("offline_web_app", BACKEND / "app.py")
        module = importlib.util.module_from_spec(spec)
        context.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
    assert config["PYCONLYSE_AUTH_USERS_FILE"] == str(tmp_path / "Pyconlyse" / "web-accounts.json")
    events.users.assert_called_once_with(required=True)
    events.socketio.return_value.run.assert_not_called()
    return module


def test_environment_file_preserves_existing_values_and_skips_malformed_lines(web_module, tmp_path):
    path = tmp_path / "test.env"
    path.write_text(
        "# fixture\n\nmalformed\nexport SOURCE = 'first=one'\nSOURCE=second\n"
        'NAME = "quoted value"\nPYCONLYSE_REQUIRE_WEB_LOGIN=false\n',
        encoding="utf-8",
    )
    web_module._load_project_env(str(path))
    assert os.environ["SOURCE"] == "first=one"
    assert os.environ["NAME"] == "quoted value"
    assert os.environ["PYCONLYSE_REQUIRE_WEB_LOGIN"] == "true"
    web_module._load_project_env(str(tmp_path))
    assert os.environ["SOURCE"] == "first=one"


def test_html_diagnostics_keep_no_cache_headers_and_original_filenames(web_module, monkeypatch):
    files = Mock(side_effect=lambda folder, name: Response(name))
    monkeypatch.setattr(web_module, "send_from_directory", files)
    web_module.app.config["PYCONLYSE_REQUIRE_WEB_LOGIN"] = False
    client = web_module.app.test_client()
    for name in (
        "test_ds_itest_psu.html", "test_netio_pdu.html", "test_owis_ps90.html",
        "test_standa_motors.html", "test_camera_api.html", "basler_camera.html",
    ):
        response = client.get("/" + name)
        assert response.status_code == 200 and response.get_data(as_text=True) == name
        assert files.call_args == call(str(WEB), name)
        if name != "test_ds_itest_psu.html":
            assert response.cache_control.no_cache and response.cache_control.no_store
            assert response.headers["Pragma"] == "no-cache"
            assert response.headers["Expires"] == "0"
    assert files.call_count == 6
    assert client.get("/login").headers["Location"] == "/"


@pytest.mark.parametrize("key, value, message", [
    ("PYCONLYSE_JWT_COOKIE_SECURE", "0", "SECURE must be true"),
    ("PYCONLYSE_JWT_COOKIE_CSRF_PROTECT", "no", "CSRF_PROTECT"),
    ("PYCONLYSE_JWT_COOKIE_SAMESITE", "bad", "must be Lax"),
    ("PYCONLYSE_JWT_COOKIE_SECURE", "false", "requires secure cookies"),
])
def test_invalid_cookie_policy_stops_before_registration(web_module, key, value, message):
    os.environ.update({
        "JWT_SECRET_KEY": "x" * 32,
        "PYCONLYSE_PRODUCTION": "true" if "CSRF" in key or value == "0" else "false",
        "PYCONLYSE_JWT_COOKIE_SAMESITE": "None",
        key: value,
    })
    with pytest.raises(RuntimeError, match=message):
        web_module.configure_security(Flask(__name__))


def test_missing_approval_configuration_stops_app_setup(web_module, monkeypatch):
    failure = web_module.AuthorizationError(403, "hardware_not_authorized", "test policy missing")
    monkeypatch.setattr(web_module, "authorization_required", lambda: True)
    monkeypatch.setattr(web_module, "authorization_config_from_environment", Mock(side_effect=failure))
    with pytest.raises(RuntimeError, match="configuration is invalid: test policy missing") as error:
        web_module.configure_security(Flask(__name__))
    assert error.value.__cause__ is failure
