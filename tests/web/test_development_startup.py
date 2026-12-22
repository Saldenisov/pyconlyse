import importlib
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import pytest
from flask import Blueprint

from tests._tango_stub import install_tango_stub


def development_module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web"))
    return importlib.import_module("start_pyconlyse_server")


def test_development_defaults_match_frontend_proxy(monkeypatch):
    module = development_module(monkeypatch)
    monkeypatch.setattr(module.Path, "is_dir", lambda _path: False)
    environment = {"PYCONLYSE_PRODUCTION": "true"}
    module.configure_development_environment(environment)
    assert environment["PYCONLYSE_PRODUCTION"] == "false"
    assert environment["PYCONLYSE_WEB_HOST"] == "127.0.0.1"
    assert environment["PYCONLYSE_WEB_PORT"] == "5000"
    assert environment["PYCONLYSE_ENFORCE_DEVICE_AUTH"] == "false"


def test_development_uses_existing_everest_data_root(monkeypatch):
    module = development_module(monkeypatch)
    monkeypatch.setattr(module.Path, "is_dir", lambda _path: True)
    environment = {}
    module.configure_development_environment(environment)
    assert environment["PYCONLYSE_TREATMENT_ROOT"] == "E:/DATA_VD2"


def test_explicit_development_settings_are_preserved(monkeypatch):
    module = development_module(monkeypatch)
    monkeypatch.setattr(module.Path, "is_dir", lambda _path: True)
    environment = {
        "PYCONLYSE_ALLOWED_ROOT": "C:/selected-data",
        "PYCONLYSE_ENFORCE_DEVICE_AUTH": "true",
        "PYCONLYSE_WEB_PORT": "5001",
    }
    module.configure_development_environment(environment)
    assert "PYCONLYSE_TREATMENT_ROOT" not in environment
    assert environment["PYCONLYSE_ENFORCE_DEVICE_AUTH"] == "true"
    assert environment["PYCONLYSE_WEB_PORT"] == "5001"


def test_only_reloader_supervisor_defers_queue_ownership(monkeypatch, tmp_path):
    module = development_module(monkeypatch)
    database = str(tmp_path / "custom.sqlite")
    key = "PYCONLYSE_TREATMENT_STATE_DB"
    environment = {key: database}
    with module._backend_import_environment(environment, use_reloader=True):
        # app._load_project_env uses setdefault while importing the backend.
        environment.setdefault(key, str(tmp_path / "dotenv.sqlite"))
        assert environment[key] == ""
    assert environment[key] == database
    child = dict(environment, WERKZEUG_RUN_MAIN="true")
    with module._backend_import_environment(child, use_reloader=True):
        assert child[key] == database
    with module._backend_import_environment(environment, use_reloader=False):
        assert environment[key] == database


@pytest.mark.parametrize("configured,debug", [(True, True), (True, False), (False, True), (False, False)])
def test_direct_backend_keeps_debug_without_reloading_durable_queue(monkeypatch, tmp_path, configured, debug):
    backend = Path(__file__).resolve().parents[2] / "web/backend"
    monkeypatch.syspath_prepend(str(backend))
    install_tango_stub(monkeypatch)
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "false")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "false")
    monkeypatch.setenv("PYCONLYSE_REQUIRE_WEB_LOGIN", "false")
    monkeypatch.setenv("PYCONLYSE_WEB_DEBUG", str(debug))
    monkeypatch.setenv("PYCONLYSE_AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("PYCONLYSE_TREATMENT_STATE_DB", str(tmp_path / "queue.db") if configured else "")
    calls = []
    socket = SimpleNamespace(run=lambda app, **options: calls.append(options))
    monkeypatch.setitem(sys.modules, "websocket_handler", SimpleNamespace(init_socketio=lambda app: socket))
    monkeypatch.setitem(sys.modules, "supervision_camera_setup", SimpleNamespace(configure_supervision_camera=lambda app: None))
    monkeypatch.setitem(sys.modules, "treatment_api", SimpleNamespace(treatment_api=Blueprint("treatment_api", __name__)))
    runpy.run_path(str(backend / "app.py"), run_name="__main__")
    options, = calls
    assert options["debug"] is debug
    assert options.get("use_reloader", debug) is (debug and not configured)
