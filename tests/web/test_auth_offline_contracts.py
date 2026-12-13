"""Authentication configuration and fail-closed responses in an in-process app."""

import importlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import Blueprint, Flask
from flask_jwt_extended import JWTManager, create_access_token
from jwt.exceptions import PyJWTError


@pytest.fixture
def auth_module(monkeypatch, tmp_path):
    backend = Path(__file__).resolve().parents[2] / "web" / "backend"
    monkeypatch.syspath_prepend(str(backend))
    module = importlib.import_module("auth")
    for setting in (
        "PYCONLYSE_AUTH_USERS",
        "PYCONLYSE_AUTH_USERS_FILE",
        "PYCONLYSE_PRODUCTION",
        "PYCONLYSE_LOGIN_RATE_LIMIT_ATTEMPTS",
        "PYCONLYSE_LOGIN_RATE_LIMIT_WINDOW_SECONDS",
        "PYCONLYSE_LOGIN_RATE_LIMIT_MAX_KEYS",
    ):
        monkeypatch.delenv(setting, raising=False)
    monkeypatch.setattr(module, "_REPOSITORY_ROOT", str(tmp_path / "fake-repo"))
    module.reset_login_rate_limiter()
    yield module
    module.reset_login_rate_limiter()
    module._parse_accounts.cache_clear()


@pytest.fixture
def app(auth_module, tmp_path):
    (tmp_path / "login.html").write_text("{{ error or 'Sign in' }}", encoding="utf-8")
    app = Flask(__name__, template_folder=str(tmp_path))
    app.config.update(
        TESTING=True,
        JWT_SECRET_KEY="offline-test-signing-key-only-32-bytes",
        PYCONLYSE_WEB_ACCOUNT_ADMIN=True,
    )
    JWTManager(app)
    app.register_blueprint(auth_module.auth)
    app.add_url_rule(
        "/login", "browser_login", auth_module.browser_login, methods=["GET", "POST"]
    )
    accounts = Blueprint("web_accounts", __name__)

    @accounts.route("/change-password")
    def change_password():
        return "Test destination"

    app.register_blueprint(accounts)
    return app


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("{", "must be a JSON object"),
        ("[]", "must define at least one user"),
        ('{" ": "synthetic"}', "usernames must be non-empty strings"),
        ('{"fixture": 3}', "must be password hashes or account objects"),
        (
            '{"fixture": {"password_hash":"synthetic","roles":[],"web_admin":1}}',
            "flags must be booleans",
        ),
        (
            '{"fixture": {"password_hash":"synthetic","roles":["observer","observer"]}}',
            "roles for 'fixture' must be unique strings",
        ),
        (
            '{"fixture": "pbkdf2:invalid$salt$encoded"}',
            "must contain Werkzeug password hashes",
        ),
    ],
)
def test_malformed_account_configuration_is_rejected(
    auth_module, monkeypatch, raw, message
):
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS", raw)
    with pytest.raises(RuntimeError, match=message):
        auth_module.configured_accounts(required=True)


def test_required_accounts_cannot_be_empty(auth_module):
    assert auth_module.configured_accounts() == {}
    with pytest.raises(RuntimeError, match="must define at least one user"):
        auth_module.configured_accounts(required=True)


def test_inline_and_file_configuration_are_mutually_exclusive(
    auth_module, monkeypatch, tmp_path
):
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS", json.dumps({"fixture": "synthetic"}))
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS_FILE", str(tmp_path / "unused.json"))
    with pytest.raises(RuntimeError, match="Set only one"):
        auth_module.configured_accounts()


@pytest.mark.parametrize("filename", ["relative.json", "absent.json"])
def test_account_file_requires_an_existing_absolute_file(
    auth_module, monkeypatch, tmp_path, filename
):
    path = filename if filename == "relative.json" else str(tmp_path / filename)
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS_FILE", path)
    with pytest.raises(RuntimeError, match="absolute regular file"):
        auth_module.configured_accounts()


def test_production_rejects_account_file_inside_repository(auth_module, monkeypatch):
    root = Path(auth_module._REPOSITORY_ROOT)
    root.mkdir()
    path = root / "synthetic-accounts.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS_FILE", str(path))
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    with pytest.raises(RuntimeError, match="must be outside the repository"):
        auth_module.configured_accounts()


def test_production_accepts_external_account_file_on_another_drive(
    auth_module, monkeypatch, tmp_path
):
    path = tmp_path / "synthetic-accounts.json"
    path.write_text('{"fixture":"pbkdf2:sha256:1$salt$encoded"}', encoding="utf-8")
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS_FILE", str(path))
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    compare = Mock(side_effect=ValueError("paths on different drives"))
    with monkeypatch.context() as paths:
        paths.setattr(auth_module.os.path, "commonpath", compare)
        assert auth_module.configured_accounts()["fixture"]["roles"] == []
    compare.assert_called_once_with([str(path), auth_module._REPOSITORY_ROOT])


@pytest.mark.parametrize(
    ("failure", "message"),
    [("size", "too large"), ("read", "cannot be read")],
)
def test_unreadable_or_oversized_account_file_fails_closed(
    auth_module, monkeypatch, tmp_path, failure, message
):
    path = tmp_path / "synthetic-accounts.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS_FILE", str(path))
    if failure == "size":
        monkeypatch.setattr(auth_module, "_MAX_AUTH_USERS_BYTES", 1)
    else:
        monkeypatch.setattr(
            auth_module,
            "open",
            Mock(side_effect=OSError("test read failure")),
            raising=False,
        )
    with pytest.raises(RuntimeError, match=message):
        auth_module.configured_accounts()


def test_invalid_client_address_is_not_local(app, auth_module):
    with app.test_request_context(
        "/", environ_overrides={"REMOTE_ADDR": "not-an-address"}
    ):
        assert auth_module.is_local_web_request() is False


def test_invalid_browser_cookie_is_treated_as_unauthenticated(
    app, auth_module, monkeypatch
):
    verify = Mock(side_effect=PyJWTError("synthetic validation failure"))
    monkeypatch.setattr(auth_module, "verify_jwt_in_request", verify)
    with app.test_request_context("/login"):
        assert auth_module.browser_session() is None
    verify.assert_called_once_with(optional=True)
    assert app.test_client().get("/login").get_data(as_text=True) == "Sign in"


@pytest.mark.parametrize(
    ("claims", "target"),
    [
        ({}, "/treatment"),
        ({"password_change_required": True}, "/change-password"),
    ],
)
def test_authenticated_browser_login_redirects_to_the_permitted_destination(
    app, auth_module, monkeypatch, claims, target
):
    monkeypatch.setattr(
        auth_module, "browser_session", lambda: {"sub": "fixture", **claims}
    )
    response = app.test_client().get("/login", query_string={"next": "/treatment"})
    assert response.status_code == 302
    assert response.headers["Location"] == target
    assert response.cache_control.no_store


@pytest.mark.parametrize(
    "credentials", [[], {"username": "fixture"}, {"username": 1, "password": "test"}]
)
def test_malformed_login_payload_does_not_read_account_configuration(
    app, auth_module, monkeypatch, credentials
):
    read_accounts = Mock()
    monkeypatch.setattr(auth_module, "configured_accounts", read_accounts)
    response = app.test_client().post("/api/login", json=credentials)
    assert response.status_code == 400
    assert response.get_json() == {"msg": "Missing username or password"}
    read_accounts.assert_not_called()


def test_invalid_configuration_returns_a_generic_login_error(app, monkeypatch):
    monkeypatch.setenv("PYCONLYSE_AUTH_USERS", "{")
    response = app.test_client().post(
        "/api/login", json={"username": "fixture", "password": "test"}
    )
    assert response.status_code == 503
    assert response.get_json() == {"msg": "Authentication is not configured"}


def test_password_checker_failure_returns_a_generic_login_error(
    app, auth_module, monkeypatch
):
    account = {"password_hash": "test", "web_admin": False, "roles": []}
    monkeypatch.setattr(
        auth_module, "configured_accounts", lambda: {"fixture": account}
    )
    monkeypatch.setattr(
        auth_module,
        "check_password_hash",
        Mock(side_effect=ValueError("test hash failure")),
    )
    response = app.test_client().post(
        "/api/login", json={"username": "fixture", "password": "test"}
    )
    assert response.status_code == 503
    assert response.get_json() == {"msg": "Authentication is not configured"}


def test_in_flight_throttle_response_preserves_retry_after_in_browser(
    app, auth_module, monkeypatch
):
    account = {"password_hash": "test", "web_admin": False, "roles": []}
    monkeypatch.setattr(
        auth_module, "configured_accounts", lambda: {"fixture": account}
    )
    monkeypatch.setenv("PYCONLYSE_LOGIN_RATE_LIMIT_ATTEMPTS", "1")
    monkeypatch.setenv("PYCONLYSE_LOGIN_RATE_LIMIT_WINDOW_SECONDS", "10")
    monkeypatch.setattr(auth_module, "_monotonic", lambda: 10)

    def rejected_password(_hash, _password):
        configuration = auth_module.login_rate_limit_configuration()
        assert auth_module._record_login_failure("127.0.0.1", configuration) is None
        return False

    monkeypatch.setattr(auth_module, "check_password_hash", rejected_password)
    response = app.test_client().post(
        "/login", data={"username": "fixture", "password": "test"}
    )
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "10"
    assert response.get_data(as_text=True) == "Too many login attempts"
    assert response.cache_control.no_store


def test_recording_a_failure_at_capacity_does_not_evict_an_active_client(
    auth_module, monkeypatch
):
    monkeypatch.setattr(auth_module, "_monotonic", lambda: 10)
    configuration = auth_module.LoginRateLimitConfiguration(
        attempts=2, window_seconds=5, max_keys=1
    )

    assert auth_module._record_login_failure("existing-fixture", configuration) is None
    assert auth_module._record_login_failure("new-fixture", configuration) == 5
    assert list(auth_module._LOGIN_FAILURES) == ["existing-fixture"]


def test_status_denies_a_session_for_an_account_that_no_longer_exists(app):
    with app.app_context():
        token = create_access_token("removed-fixture-account")
    response = app.test_client().get(
        "/api/status", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401
    assert response.get_json() == {"authenticated": False}
