import importlib
import json
import os
import re
import sys
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from flask import Flask, jsonify
from flask_jwt_extended import JWTManager
from werkzeug.security import generate_password_hash

BACKEND_DIR = Path(__file__).resolve().parents[2] / "web" / "backend"
WEB_DIR = BACKEND_DIR.parent

from tests.web._hardware_authorization_test_support import (
    simulate_hardware_authorization_service_acl,
)


@pytest.fixture
def t11_environment(monkeypatch, tmp_path):
    root = tmp_path / "external-t11"
    approval = root / "approvals"
    consumed = root / "consumed"
    approval.mkdir(parents=True)
    consumed.mkdir()
    policy = root / "policy.json"
    policy.write_text(json.dumps({
        "version": 1,
        "subjects": {"test-user": {"roles": ["operator"]}},
        "roles": {"operator": {}},
        "operations": [],
        "starter_servers": {},
    }), encoding="utf-8")
    monkeypatch.setenv("PYCONLYSE_HARDWARE_POLICY_PATH", str(policy))
    monkeypatch.setenv("PYCONLYSE_HARDWARE_APPROVAL_DIR", str(approval))
    monkeypatch.setenv("PYCONLYSE_HARDWARE_CONSUMED_DIR", str(consumed))
    simulate_hardware_authorization_service_acl(
        monkeypatch,
        policy_path=policy,
        approval_dir=approval,
        consumed_dir=consumed,
    )
    yield root


def _is_web_module(module):
    module_file = getattr(module, "__file__", None)
    if not module_file:
        return False
    try:
        Path(module_file).resolve().relative_to(WEB_DIR.resolve())
    except (OSError, ValueError):
        return False
    return True


@pytest.fixture(autouse=True)
def isolate_tango_environment(monkeypatch):
    from tests._tango_stub import install_tango_stub
    install_tango_stub(monkeypatch)
    original_sys_path = list(sys.path)
    original_web_modules = {
        name: module for name, module in sys.modules.items() if _is_web_module(module)
    }
    for module_dir in (WEB_DIR, BACKEND_DIR):
        if str(module_dir) not in sys.path:
            sys.path.insert(0, str(module_dir))
    original_values = {
        name: os.environ.get(name)
        for name in ("TANGO_HOST", "PYCONLYSE_TANGO_HOST")
    }
    for name in original_values:
        monkeypatch.setenv(name, "stub.invalid:1")
    yield
    for name, value in original_values.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    for name, module in tuple(sys.modules.items()):
        if name not in original_web_modules and _is_web_module(module):
            sys.modules.pop(name, None)
    sys.modules.update(original_web_modules)
    sys.path[:] = original_sys_path


@pytest.fixture
def auth_client(monkeypatch):
    password_hash = generate_password_hash("test-password")
    monkeypatch.setenv(
        "PYCONLYSE_AUTH_USERS", f'{{"test-user": "{password_hash}"}}'
    )
    auth_module = importlib.import_module("auth")
    app = Flask(__name__)
    app.config.update(
        JWT_SECRET_KEY="test-secret",
        JWT_TOKEN_LOCATION=["cookies"],
        JWT_COOKIE_HTTPONLY=True,
        JWT_COOKIE_CSRF_PROTECT=False,
    )
    JWTManager(app)
    app.register_blueprint(auth_module.auth)
    return app.test_client()


@pytest.fixture
def browser_client(monkeypatch, tmp_path):
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "false")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "false")
    monkeypatch.setenv("PYCONLYSE_REQUIRE_WEB_LOGIN", "true")
    monkeypatch.delenv("PYCONLYSE_AUTH_USERS_FILE", raising=False)
    monkeypatch.setenv(
        "PYCONLYSE_AUTH_USERS",
        json.dumps({"test-user": generate_password_hash("test-password")}),
    )
    app_module = importlib.import_module("app")
    (tmp_path / "index.html").write_text("<main>Pyconlyse app</main>", encoding="utf-8")
    (tmp_path / "app.js").write_text("/* app */", encoding="utf-8")
    monkeypatch.setattr(app_module, "FRONTEND_BUILD_DIR", str(tmp_path))
    return app_module.app.test_client()


def test_browser_login_protects_pages_and_returns_to_requested_url(browser_client):
    target = "/datatreatment?manifest=E%3A%5CDATA_VD2%5Cproject.json"
    for path in ("/", "/index.html", "/test_camera_api.html", target):
        response = browser_client.get(path)
        assert response.status_code == 302
        location = urlsplit(response.headers["Location"])
        assert location.path == "/login"
        assert parse_qs(location.query)["next"] == [path]
        assert response.cache_control.no_store

    assert browser_client.get("/app.js").status_code == 200
    assert browser_client.get("/api/nonexistent").status_code == 404
    assert browser_client.get("/api/status").status_code == 401

    form = browser_client.get("/login", query_string={"next": target})
    assert form.status_code == 200
    assert form.cache_control.no_store
    assert b'type="password"' in form.data

    credentials = {"next": target, "username": "test-user", "password": "test-password"}
    response = browser_client.post("/login", data={**credentials, "password": "wrong"})
    assert response.status_code == 401
    assert b"Bad username or password" in response.data
    assert browser_client.get("/").status_code == 302

    response = browser_client.post("/login", data=credentials)
    assert response.status_code == 303
    assert response.headers["Location"] == target
    assert "HttpOnly" in response.headers["Set-Cookie"]
    for path in ("/", target):
        page = browser_client.get(path)
        assert page.status_code == 200
        assert b"Pyconlyse app" in page.data

    assert browser_client.post("/api/logout").status_code == 200
    assert browser_client.get("/").status_code == 302


def test_browser_login_rejects_external_origin_and_redirect(browser_client):
    credentials = {"next": "/%2Foutside.example", "username": "test-user", "password": "test-password"}
    response = browser_client.post("/login", data=credentials, headers={"Origin": "https://outside.example"})
    assert response.status_code == 403
    assert browser_client.get("/").status_code == 302

    response = browser_client.post("/login", data=credentials, headers={"Origin": "http://localhost"})
    assert response.status_code == 303
    assert response.headers["Location"] == "/"


@pytest.fixture
def account_admin_app(monkeypatch, tmp_path):
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "false")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "false")
    monkeypatch.setenv("PYCONLYSE_REQUIRE_WEB_LOGIN", "true")
    monkeypatch.setenv("PYCONLYSE_WEB_ACCOUNT_ADMIN", "true")
    monkeypatch.setenv("PYCONLYSE_AUDIT_DB_PATH", str(tmp_path / "activity.sqlite3"))
    monkeypatch.delenv("PYCONLYSE_AUTH_USERS", raising=False)
    accounts_file = tmp_path / "accounts.json"
    accounts_file.write_text(json.dumps({
        "admin": {
            "password_hash": generate_password_hash("temporary-admin-password"),
            "roles": [],
            "web_admin": True,
            "must_change_password": True,
        },
        "legacy": generate_password_hash("legacy-user-password"),
    }), encoding="utf-8")
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS_FILE", str(accounts_file))
    app_module = importlib.import_module("app")
    (tmp_path / "index.html").write_text("<main>Pyconlyse app</main>", encoding="utf-8")
    monkeypatch.setattr(app_module, "FRONTEND_BUILD_DIR", str(tmp_path))
    return app_module.app


def _csrf(response):
    return re.search(rb'name="csrf_token" value="([^"]+)"', response.data)[1].decode()


def _sign_in(client, username, password, **kwargs):
    return client.post("/login", data={"username": username, "password": password}, **kwargs)


def _change_password(client, current, new):
    return client.post("/account/password", data={
        "current_password": current, "password": new, "confirm_password": new,
        "csrf_token": _csrf(client.get("/account/password")),
    })


def test_temporary_admin_password_must_be_changed_before_account_management(account_admin_app):
    client = account_admin_app.test_client()
    assert urlsplit(client.get("/admin").location).path == "/login"
    assert _sign_in(client, "admin", "temporary-admin-password").location == "/account/password"
    assert client.get("/").location == client.get("/admin").location == "/account/password"
    assert client.get("/api/status").status_code == 403

    stale_session = account_admin_app.test_client()
    cookie = client.get_cookie("access_token_cookie")
    stale_session.set_cookie(cookie.key, cookie.value)
    response = _change_password(client, "temporary-admin-password", "replacement-admin-password")
    assert response.status_code == 303
    assert parse_qs(urlsplit(response.location).query)["next"] == ["/admin"]
    assert urlsplit(stale_session.get("/account/password").location).path == "/login"
    assert _sign_in(client, "admin", "temporary-admin-password").status_code == 401
    assert _sign_in(client, "admin", "replacement-admin-password").status_code == 303
    response = client.get("/admin")
    assert response.status_code == 200 and b"Create account" in response.data
    assert response.cache_control.no_store
    activity = client.get("/admin/activity?user=admin")
    assert activity.status_code == 200 and b"Activity log" in activity.data
    assert b"temporary-admin-password" not in activity.data


def test_account_management_is_local_and_csrf_protected(account_admin_app):
    client = account_admin_app.test_client()
    remote = {"environ_overrides": {"REMOTE_ADDR": "10.20.30.99"}}
    assert client.get("/admin", **remote).status_code == 403
    assert _sign_in(client, "admin", "temporary-admin-password", **remote).status_code == 401
    assert client.get("/admin", base_url="http://other.example").status_code == 403
    assert _sign_in(client, "legacy", "legacy-user-password").status_code == 303
    assert client.get("/admin").status_code == 403
    assert client.post("/admin", data={"action": "reset", "username": "legacy"}).status_code == 403

    admin = account_admin_app.test_client()
    assert _sign_in(admin, "admin", "temporary-admin-password").status_code == 303
    assert _change_password(admin, "temporary-admin-password", "replacement-admin-password").status_code == 303
    assert _sign_in(admin, "admin", "replacement-admin-password").status_code == 303
    assert admin.post("/admin", data={"action": "reset", "username": "legacy"}).status_code == 403
    csrf_token = _csrf(admin.get("/admin"))
    reset = admin.post("/admin", data={"action": "reset", "username": "legacy", "csrf_token": csrf_token})
    assert reset.status_code == 200
    assert client.get("/").status_code == 302

    created = admin.post("/admin", data={"action": "create", "username": "sal.denisov", "csrf_token": csrf_token})
    assert created.status_code == 200
    temporary_password = re.search(rb"<output><code>([^<]+)</code></output>", created.data)[1].decode()
    new_user = account_admin_app.test_client()
    assert _sign_in(new_user, "sal.denisov", temporary_password).location == "/account/password"
    assert _change_password(new_user, temporary_password, "replacement-user-password").status_code == 303
    assert _sign_in(new_user, "sal.denisov", "replacement-user-password").status_code == 303
    assert new_user.get("/").status_code == 200
    assert new_user.get("/api/status").get_json()["account_url"] == "/account/password"
    assert new_user.get("/admin").status_code == 403
    assert new_user.get("/admin/activity").status_code == 403


def test_admin_can_set_a_custom_temporary_password_for_a_regular_account(account_admin_app):
    admin = account_admin_app.test_client()
    assert _sign_in(admin, "admin", "temporary-admin-password").status_code == 303
    assert _change_password(admin, "temporary-admin-password", "replacement-admin-password").status_code == 303
    assert _sign_in(admin, "admin", "replacement-admin-password").status_code == 303
    page = admin.get("/admin")
    assert b"Set your own temporary password" in page.data
    password = "custom-temporary-password"
    payload = {"action": "reset", "username": "legacy", "password": password, "csrf_token": _csrf(page)}

    assert admin.post("/admin", data={**payload, "password": "short"}).status_code == 400
    assert admin.post("/admin", data={**payload, "username": "admin"}).status_code == 400
    reset = admin.post("/admin", data=payload)
    assert reset.status_code == 200 and b"Temporary password set for" in reset.data
    assert password.encode() not in reset.data
    assert password.encode() not in admin.get("/admin/activity").data

    user = account_admin_app.test_client()
    assert _sign_in(user, "legacy", "legacy-user-password").status_code == 401
    assert _sign_in(user, "legacy", password).location == "/account/password"
    assert user.get("/api/status").status_code == 403
    assert _change_password(user, password, "legacy-replacement-password").status_code == 303
    assert _sign_in(user, "legacy", password).status_code == 401
    assert _sign_in(user, "legacy", "legacy-replacement-password").status_code == 303


def test_login_uses_configured_credentials_and_httponly_cookie(auth_client):
    response = auth_client.post(
        "/api/login", json={"username": "test-user", "password": "test-password"}
    )

    assert response.status_code == 200
    assert response.get_json() == {"login": True}
    assert "access_token_cookie=" in response.headers["Set-Cookie"]
    assert "HttpOnly" in response.headers["Set-Cookie"]


def test_login_does_not_accept_removed_hardcoded_credentials(auth_client):
    response = auth_client.post(
        "/api/login", json={"username": "admin", "password": "sad"}
    )

    assert response.status_code == 401


def test_login_is_unavailable_without_configured_users(monkeypatch):
    monkeypatch.delenv("PYCONLYSE_AUTH_USERS", raising=False)
    auth_module = importlib.import_module("auth")
    app = Flask(__name__)
    app.config.update(
        JWT_SECRET_KEY="test-secret",
        JWT_TOKEN_LOCATION=["cookies"],
        JWT_COOKIE_HTTPONLY=True,
        JWT_COOKIE_CSRF_PROTECT=False,
    )
    JWTManager(app)
    app.register_blueprint(auth_module.auth)

    response = app.test_client().post(
        "/api/login", json={"username": "admin", "password": "sad"}
    )

    assert response.status_code == 503
    assert response.get_json() == {"msg": "Authentication is not configured"}


@pytest.mark.parametrize(
    ("production", "device_auth", "expected_calls"),
    [
        ("true", None, 1),
        ("true", "false", 1),
        ("false", None, 0),
        ("false", "false", 0),
    ],
)
def test_device_auth_requires_jwt_in_production(
    monkeypatch, production, device_auth, expected_calls
):
    device_module = importlib.import_module("device_api")
    jwt_checks = []
    monkeypatch.setattr(
        device_module,
        "verify_jwt_in_request",
        lambda: jwt_checks.append("required"),
    )
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", production)
    if device_auth is None:
        monkeypatch.delenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", raising=False)
    else:
        monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", device_auth)

    with Flask(__name__).test_request_context("/api/device/test/command"):
        device_module._maybe_require_auth()

    assert len(jwt_checks) == expected_calls


def test_production_cookie_auth_requires_csrf_for_device_mutations(monkeypatch):
    password_hash = generate_password_hash("test-password")
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "true")
    monkeypatch.setenv(
        "PYCONLYSE_AUTH_USERS", f'{{"test-user": "{password_hash}"}}'
    )
    auth_module = importlib.import_module("auth")
    device_module = importlib.import_module("device_api")
    app = Flask(__name__)
    app.config.update(
        JWT_SECRET_KEY="0123456789abcdef0123456789abcdef",
        JWT_TOKEN_LOCATION=["cookies"],
        JWT_COOKIE_SECURE=True,
        JWT_COOKIE_HTTPONLY=True,
        JWT_COOKIE_SAMESITE="Lax",
        JWT_COOKIE_CSRF_PROTECT=True,
    )
    JWTManager(app)
    app.register_blueprint(auth_module.auth)

    @app.post("/api/protected-device-mutation")
    def protected_device_mutation():
        device_module._maybe_require_auth()
        return jsonify({"success": True})

    client = app.test_client()
    login_response = client.post(
        "/api/login",
        base_url="https://control.example.test",
        json={"username": "test-user", "password": "test-password"},
    )

    cookies = SimpleCookie()
    for header in login_response.headers.getlist("Set-Cookie"):
        cookies.load(header)
    assert login_response.status_code == 200
    assert cookies["access_token_cookie"]["httponly"] is True
    assert cookies["csrf_access_token"]["httponly"] == ""

    missing_csrf_response = client.post(
        "/api/protected-device-mutation",
        base_url="https://control.example.test",
    )
    assert missing_csrf_response.status_code == 401

    csrf_response = client.post(
        "/api/protected-device-mutation",
        base_url="https://control.example.test",
        headers={"X-CSRF-TOKEN": cookies["csrf_access_token"].value},
    )
    assert csrf_response.status_code == 200
    assert csrf_response.get_json() == {"success": True}


def test_production_security_configuration_requires_explicit_values(monkeypatch):
    monkeypatch.delenv("PYCONLYSE_PRODUCTION", raising=False)
    app_module = importlib.import_module("app")
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("PYCONLYSE_AUTH_USERS", raising=False)
    monkeypatch.delenv("PYCONLYSE_CORS_ORIGINS", raising=False)
    isolated_app = Flask(__name__)

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        app_module.configure_security(isolated_app)


def test_production_security_configuration_uses_secure_cookie_csrf_and_cors(
    monkeypatch, t11_environment,
):
    monkeypatch.delenv("PYCONLYSE_PRODUCTION", raising=False)
    app_module = importlib.import_module("app")
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    monkeypatch.setenv("JWT_SECRET_KEY", "0123456789abcdef0123456789abcdef")
    monkeypatch.setenv(
        "PYCONLYSE_AUTH_USERS",
        f'{{"test-user": "{generate_password_hash("test-password")}"}}',
    )
    monkeypatch.setenv("PYCONLYSE_CORS_ORIGINS", "https://control.example.test")
    app_module = importlib.import_module("app")
    isolated_app = Flask(__name__)

    app_module.configure_security(isolated_app)

    assert isolated_app.config["JWT_COOKIE_SECURE"] is True
    assert isolated_app.config["JWT_COOKIE_CSRF_PROTECT"] is True
    assert isolated_app.config["JWT_COOKIE_HTTPONLY"] is True
    assert isolated_app.config["JWT_COOKIE_SAMESITE"] == "Lax"
    assert isolated_app.config["PYCONLYSE_CORS_ORIGINS"] == [
        "https://control.example.test"
    ]


def test_production_security_configuration_rejects_disabled_device_auth(monkeypatch):
    monkeypatch.delenv("PYCONLYSE_PRODUCTION", raising=False)
    app_module = importlib.import_module("app")
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "false")

    with pytest.raises(RuntimeError, match="PYCONLYSE_ENFORCE_DEVICE_AUTH"):
        app_module.configure_security(Flask(__name__))


def test_production_security_configuration_rejects_disabled_csrf(monkeypatch):
    monkeypatch.delenv("PYCONLYSE_PRODUCTION", raising=False)
    app_module = importlib.import_module("app")
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "true")
    monkeypatch.setenv("JWT_SECRET_KEY", "0123456789abcdef0123456789abcdef")
    monkeypatch.setenv("PYCONLYSE_JWT_COOKIE_CSRF_PROTECT", "false")

    with pytest.raises(RuntimeError, match="PYCONLYSE_JWT_COOKIE_CSRF_PROTECT"):
        app_module.configure_security(Flask(__name__))


def test_production_security_configuration_rejects_wildcard_cors(monkeypatch):
    monkeypatch.delenv("PYCONLYSE_PRODUCTION", raising=False)
    app_module = importlib.import_module("app")
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "true")
    monkeypatch.setenv("JWT_SECRET_KEY", "0123456789abcdef0123456789abcdef")
    monkeypatch.setenv("PYCONLYSE_CORS_ORIGINS", "*")

    with pytest.raises(RuntimeError, match="PYCONLYSE_CORS_ORIGINS"):
        app_module.configure_security(Flask(__name__))


def test_production_startup_rejects_disabled_device_authentication():
    production_module = importlib.import_module("start_production")
    environment = {
        "JWT_SECRET_KEY": "0123456789abcdef0123456789abcdef",
        "PYCONLYSE_AUTH_USERS": (
            f'{{"test-user": "{generate_password_hash("test-password")}"}}'
        ),
        "PYCONLYSE_ENFORCE_DEVICE_AUTH": "false",
    }

    with pytest.raises(RuntimeError, match="PYCONLYSE_ENFORCE_DEVICE_AUTH"):
        production_module.configure_production_environment(environment)


def test_production_startup_rejects_disabled_csrf():
    production_module = importlib.import_module("start_production")
    environment = {
        "JWT_SECRET_KEY": "0123456789abcdef0123456789abcdef",
        "PYCONLYSE_AUTH_USERS": (
            f'{{"test-user": "{generate_password_hash("test-password")}"}}'
        ),
        "PYCONLYSE_ENFORCE_DEVICE_AUTH": "true",
        "PYCONLYSE_JWT_COOKIE_CSRF_PROTECT": "false",
    }

    with pytest.raises(RuntimeError, match="PYCONLYSE_JWT_COOKIE_CSRF_PROTECT"):
        production_module.configure_production_environment(environment)


def test_production_security_configuration_rejects_plaintext_passwords(monkeypatch):
    monkeypatch.delenv("PYCONLYSE_PRODUCTION", raising=False)
    app_module = importlib.import_module("app")
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "true")
    monkeypatch.setenv("JWT_SECRET_KEY", "0123456789abcdef0123456789abcdef")
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS", '{"test-user": "test-password"}')

    with pytest.raises(RuntimeError, match="password hashes"):
        app_module.configured_users()
