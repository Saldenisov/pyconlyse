"""Serve Pyconlyse on the ELYSE laboratory network."""

import os
from pathlib import Path
import secrets


def configure_local_environment(environ=None):
    environ = os.environ if environ is None else environ
    environ.setdefault("PYCONLYSE_VD2_CAMERA_ONLY", "1")
    environ.setdefault("PYCONLYSE_VD2_TANGO_COORDINATOR", "vd2/experiment/controller")
    local_data = Path(environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    supervision_data = local_data / "Pyconlyse" / "SuperVisionVI"
    environ.setdefault("PYCONLYSE_AUDIT_DB_PATH", str(local_data / "Pyconlyse" / "web-activity.sqlite3"))
    environ.setdefault("PYCONLYSE_VD2_FLASH_LAMP_HOST", "10.20.30.48")
    environ.setdefault("PYCONLYSE_VD2_FLASH_LAMP_KEY_FILE", str(local_data / "Pyconlyse" / "vd2-lamp-gate.key"))
    environ.setdefault("ELYSE_SUPERVISION_CAMERA_ANALYSIS", "0")
    # Explicit values prevent an inherited production configuration from changing
    # laboratory startup after a reboot. Access is limited by the host firewall
    # and the ELYSE laboratory network.
    environ.update({
        "PYCONLYSE_PRODUCTION": "false",
        "PYCONLYSE_ENFORCE_DEVICE_AUTH": "false",
        "PYCONLYSE_REQUIRE_WEB_LOGIN": "true",
        "PYCONLYSE_WEB_ACCOUNT_ADMIN": "true",
        "PYCONLYSE_JWT_COOKIE_SECURE": "false",
        "PYCONLYSE_JWT_COOKIE_CSRF_PROTECT": "false",
        "PYCONLYSE_JWT_COOKIE_SAMESITE": "Lax",
        "PYCONLYSE_WEB_HOST": "0.0.0.0",
        "PYCONLYSE_WEB_PORT": "5000",
        "PYCONLYSE_WEB_DEBUG": "false",
        "PYCONLYSE_TREATMENT_CACHE_DIR": "D:/Pyconlyse/treatment_cache",
        "ACQ_LOCAL_CONSOLE_ENABLED": "true",
        "ACQ_LOCAL_CONSOLE_ORIGIN": "http://127.0.0.1:5000",
        "ACQ_LOCAL_CONSOLE_KEY_FILE": str(supervision_data / "local-console.key"),
        "ACQ_LOCAL_CONSOLE_DB_FILE": str(supervision_data / "local-approvals.sqlite3"),
        "PYCONLYSE_CORS_ORIGINS": (
            "http://127.0.0.1:5000,http://localhost:5000,"
            "http://10.20.30.202:5000,http://129.175.100.128:5000,"
            "http://127.0.0.1:3000,http://localhost:3000"
        ),
    })
    environ.setdefault("ELYSE_SUPERVISION_VI_REMOTE_ORIGIN", "http://10.20.30.202:5000")
    environ.setdefault("ELYSE_SUPERVISION_VI_LAB_NETWORK", "10.20.30.0/24")


def provision_local_console_key(environ):
    key_path = Path(environ["ACQ_LOCAL_CONSOLE_KEY_FILE"])
    key_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        return
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(secrets.token_bytes(64))


if __name__ == "__main__":
    configure_local_environment()
    provision_local_console_key(os.environ)
    from start_pyconlyse_server import main
    main()
