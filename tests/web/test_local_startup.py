import importlib
from pathlib import Path


def test_local_startup_overrides_inherited_production_settings(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web"))
    local = importlib.import_module("start_local")
    development = importlib.import_module("start_pyconlyse_server")
    environment = {
        "PYCONLYSE_PRODUCTION": "true",
        "PYCONLYSE_ENFORCE_DEVICE_AUTH": "true",
        "PYCONLYSE_WEB_HOST": "0.0.0.0",
        "PYCONLYSE_WEB_DEBUG": "true",
        "PYCONLYSE_TREATMENT_ROOT": str(tmp_path),
        "LOCALAPPDATA": str(tmp_path),
        "ACQ_LOCAL_CONSOLE_KEY_FILE": "F:/old/local-console.key",
        "ACQ_LOCAL_CONSOLE_DB_FILE": "F:/old/local-approvals.sqlite3",
    }
    local.configure_local_environment(environment)
    development.configure_development_environment(environment)
    assert environment["PYCONLYSE_PRODUCTION"] == "false"
    assert environment["PYCONLYSE_ENFORCE_DEVICE_AUTH"] == "false"
    assert environment["PYCONLYSE_REQUIRE_WEB_LOGIN"] == "true"
    assert environment["PYCONLYSE_WEB_ACCOUNT_ADMIN"] == "true"
    assert environment["PYCONLYSE_WEB_HOST"] == "127.0.0.1"
    assert environment["PYCONLYSE_WEB_PORT"] == "5443"
    assert environment["PYCONLYSE_JWT_COOKIE_SECURE"] == "true"
    assert environment["PYCONLYSE_WEB_DEBUG"] == "false"
    control_dir = tmp_path / "Pyconlyse" / "SuperVisionVI"
    key = control_dir / "local-console.key"
    assert Path(environment["ACQ_LOCAL_CONSOLE_KEY_FILE"]) == key
    assert Path(environment["ACQ_LOCAL_CONSOLE_DB_FILE"]) == control_dir / "local-approvals.sqlite3"
    local.provision_local_console_key(environment)
    first_key = key.read_bytes()
    assert len(first_key) == 64
    local.provision_local_console_key(environment)
    assert key.read_bytes() == first_key
    assert set(environment["PYCONLYSE_CORS_ORIGINS"].split(",")) == {
        "https://127.0.0.1:5443", "https://10.20.30.202:5443",
    }
