from pathlib import Path
import importlib

import pytest
from werkzeug.test import Client
from werkzeug.wrappers import Request, Response


@pytest.fixture
def tls(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web"))
    return importlib.import_module("pyconlyse_https")


@Request.application
def example(request):
    response = Response(request.cookies.get("access_token_cookie", "anonymous"))
    response.set_cookie("access_token_cookie", "new", httponly=True, samesite="Lax")
    return response


def test_secure_sessions_do_not_reuse_http_cookies(tls):
    client = Client(tls.secure_site(example, "10.20.30.202"), use_cookies=False)
    base = "https://10.20.30.202:5443"
    args = dict(base_url=base, environ_overrides={"REMOTE_ADDR": "10.20.30.51"})
    result = client.get("/", headers={"Origin": base, "Cookie": "access_token_cookie=old"}, **args)
    assert result.text == "anonymous"
    assert result.headers["Permissions-Policy"] == "microphone=(self)"
    assert result.headers["Set-Cookie"].startswith("__Host-pyconlyse-access_token_cookie=new;")
    assert "; Secure" in result.headers["Set-Cookie"]
    assert client.get("/", headers={"Cookie": "__Host-pyconlyse-access_token_cookie=new"}, **args).text == "new"


@pytest.mark.parametrize("peer,host,origin", [
    ("10.20.30.12", "localhost:5443", None),
    ("10.20.30.12", "10.20.30.202:5443", "http://10.20.30.202:5000"),
    ("10.20.30.12", "10.20.30.202:5443", "null"),
    ("192.0.2.1", "10.20.30.202:5443", None),
])
def test_lan_origin_and_peer_restrictions(tls, peer, host, origin):
    client = Client(tls.secure_site(example, "10.20.30.202"))
    result = client.post("/", base_url="https://" + host, headers={"Origin": origin} if origin else {},
                         environ_overrides={"REMOTE_ADDR": peer})
    assert result.status_code == 403


def test_missing_tls_never_starts_plaintext_app(tls, tmp_path):
    module = importlib.import_module("start_local")
    env = {"LOCALAPPDATA": str(tmp_path), "ELYSE_SUPERVISION_VI_REMOTE_ORIGIN": "http://10.20.30.202:5000"}
    module.configure_local_environment(env)
    folder = tls.directory(env)
    assert env["PYCONLYSE_HTTPS_DIR"] == str(folder)
    assert set(tls.ORIGINS) == set(env["PYCONLYSE_CORS_ORIGINS"].split(","))
    assert env["ACQ_LOCAL_CONSOLE_ORIGIN"] == "https://127.0.0.1:5443"
    assert env["ELYSE_SUPERVISION_VI_REMOTE_ORIGIN"] == "https://10.20.30.202:5443"
    assert env["PYCONLYSE_REQUIRE_WEB_LOGIN"] == "true"
    assert "0.0.0.0" not in tls.ADDRESSES
    with pytest.raises(RuntimeError, match="certificate"):
        with tls.listeners(example, None):
            pytest.fail("HTTP fallback")


@pytest.mark.parametrize("ip,host,peer", [
    ("127.0.0.1", "localhost", "127.0.0.1"),
    ("127.0.0.1", "127.0.0.1", "127.0.0.1"),
    ("10.20.30.202", "everest", "10.20.30.2"),
    ("10.20.30.202", "10.20.30.202", "10.20.30.22"),
])
def test_legacy_links_redirect_without_echoing_cookies_or_serving_api(tls, ip, host, peer):
    client = Client(tls.redirect_site(ip), use_cookies=False)
    args = dict(base_url=f"http://{host}:5000", environ_overrides={"REMOTE_ADDR": peer})
    for path in ("/", "/login?next=%2Fpump-probe-v0", "/api/status", "/experiment-preparation?experiment=V0&autostart=1"):
        result = client.get(path, headers={"Cookie": "access_token_cookie=old"}, **args)
        assert result.status_code == 302 and result.location == f"https://{ip}:5443{path}"
        assert not result.data and "Set-Cookie" not in result.headers
        assert client.head(path, **args).location == result.location
    for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
        result = client.open("/api/elyse/stop", method=method, **args)
        assert result.status_code == 403 and "Location" not in result.headers
    assert client.get("/socket.io/", headers={"Upgrade": "websocket"}, **args).status_code == 403


def test_redirect_requires_matching_host_and_real_peer(tls):
    client = Client(tls.redirect_site("10.20.30.202"))
    for host, peer in [("attacker.test", "10.20.30.2"), ("127.0.0.1", "10.20.30.2"),
                       ("10.20.30.202", "192.0.2.3")]:
        r = client.get("/", base_url=f"http://{host}:5000", environ_overrides={"REMOTE_ADDR":peer},
                       headers={"X-Forwarded-For":"10.20.30.2"})
        assert r.status_code == 403 and "Location" not in r.headers
    secure = Client(tls.secure_site(example,"127.0.0.1"))
    local = dict(environ_overrides={"REMOTE_ADDR":"127.0.0.1"})
    assert secure.get("/", base_url="http://127.0.0.1:5443", **local).status_code == 403
    assert secure.get("/login", base_url="https://localhost:5443", **local).location == "https://127.0.0.1:5443/login"


def test_secure_login_status_and_signout(tls):
    from flask import Flask, jsonify
    from flask_jwt_extended import (
        JWTManager, create_access_token, get_jwt_identity, jwt_required,
        set_access_cookies, unset_jwt_cookies,
    )

    example_app = Flask(__name__)
    example_app.config.update(JWT_SECRET_KEY="test-" * 10, JWT_TOKEN_LOCATION=["cookies"],
                              JWT_COOKIE_CSRF_PROTECT=False)
    JWTManager(example_app)

    @example_app.post("/login")
    def login():
        response = jsonify(ok=True)
        set_access_cookies(response, create_access_token(identity="test-operator"))
        return response

    @example_app.get("/status")
    @jwt_required()
    def status():
        return jsonify(user=get_jwt_identity())

    @example_app.post("/logout")
    def logout():
        response = jsonify(ok=True)
        unset_jwt_cookies(response)
        return response

    client = Client(tls.secure_site(example_app, "127.0.0.1"))
    base = "https://127.0.0.1:5443"
    args = dict(base_url=base, environ_overrides={"REMOTE_ADDR": "127.0.0.1"}, headers={"Origin": base})
    assert client.get("/status", **args).status_code == 401
    assert client.post("/login", **args).status_code == 200
    assert client.get("/status", **args).json["user"] == "test-operator"
    assert client.post("/logout", **args).status_code == 200
    assert client.get("/status", **args).status_code == 401
