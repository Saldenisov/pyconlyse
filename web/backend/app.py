import os
import secrets
from pathlib import Path


MINIMUM_JWT_SECRET_BYTES = 32


def _load_project_env(path: str) -> None:
    if not path or not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text or text.startswith("#"):
                    continue
                if "=" not in text:
                    continue
                key, value = text.split("=", 1)
                key = key.strip()
                value = value.strip()
                if key.startswith("export "):
                    key = key[len("export "):].strip()
                if value.startswith(("'", '"')) and value.endswith(("'", '"')) and len(value) >= 2:
                    value = value[1:-1]
                os.environ.setdefault(key, value)
    except OSError:
        return


def _env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "y", "on")


def _env_origins(name, default):
    value = os.environ.get(name)
    if value is None:
        return list(default)
    origins = [origin.strip() for origin in value.split(",") if origin.strip()]
    if "*" in origins:
        raise RuntimeError(f"{name} must not contain '*'")
    return origins


def _validate_production_jwt_secret(jwt_secret):
    """Reject short JWT signing secrets in production only."""
    if len(jwt_secret.encode("utf-8")) < MINIMUM_JWT_SECRET_BYTES:
        raise RuntimeError(
            "JWT_SECRET_KEY must be at least 32 bytes in production"
        )


def configure_security(flask_app):
    """Configure security-sensitive web settings from the environment."""
    production = _env_bool("PYCONLYSE_PRODUCTION", False)
    if production and not _env_bool("PYCONLYSE_ENFORCE_DEVICE_AUTH", True):
        raise RuntimeError("PYCONLYSE_ENFORCE_DEVICE_AUTH must be true in production")
    jwt_secret = os.environ.get("JWT_SECRET_KEY", "").strip()
    if not jwt_secret:
        if production:
            raise RuntimeError("JWT_SECRET_KEY must be set in production")
        jwt_secret = secrets.token_urlsafe(48)
    elif production:
        _validate_production_jwt_secret(jwt_secret)

    cookie_secure = _env_bool("PYCONLYSE_JWT_COOKIE_SECURE", production)
    if production and not cookie_secure:
        raise RuntimeError("PYCONLYSE_JWT_COOKIE_SECURE must be true in production")
    csrf_protect = _env_bool("PYCONLYSE_JWT_COOKIE_CSRF_PROTECT", production)
    if production and not csrf_protect:
        raise RuntimeError(
            "PYCONLYSE_JWT_COOKIE_CSRF_PROTECT must be true in production"
        )

    same_site = os.environ.get("PYCONLYSE_JWT_COOKIE_SAMESITE", "Lax").strip().lower()
    same_site_values = {"lax": "Lax", "strict": "Strict", "none": "None"}
    if same_site not in same_site_values:
        raise RuntimeError("PYCONLYSE_JWT_COOKIE_SAMESITE must be Lax, Strict, or None")
    if same_site == "none" and not cookie_secure:
        raise RuntimeError("PYCONLYSE_JWT_COOKIE_SAMESITE=None requires secure cookies")

    origins = _env_origins(
        "PYCONLYSE_CORS_ORIGINS",
        () if production else ("http://localhost:3000", "http://127.0.0.1:3000"),
    )
    flask_app.config.update(
        JWT_SECRET_KEY=jwt_secret,
        JWT_TOKEN_LOCATION=["cookies"],
        JWT_COOKIE_SECURE=cookie_secure,
        JWT_COOKIE_HTTPONLY=True,
        JWT_COOKIE_SAMESITE=same_site_values[same_site],
        JWT_COOKIE_CSRF_PROTECT=csrf_protect,
        PYCONLYSE_CORS_ORIGINS=origins,
    )
    CORS(
        flask_app,
        resources={r"/api/*": {"origins": origins}},
        supports_credentials=True,
    )
    # Hardware authorization shares the existing production/local-auth gate.
    # Validation completes before blueprints register routes.
    if authorization_required():
        try:
            authorization_config_from_environment()
        except AuthorizationError as exc:
            raise RuntimeError(f"Hardware authorization configuration is invalid: {exc.message}") from exc


_load_project_env(str(Path(__file__).resolve().parents[1] / ".env"))

from flask import Flask, jsonify, redirect, request, send_from_directory, url_for  # noqa: I001
from flask_cors import CORS
from flask_jwt_extended import JWTManager
from hardware_authorization import (
    AuthorizationError,
    authorization_config_from_environment,
    authorization_required,
)

from routes import routes        # Your additional API endpoints
from folder_api import folder_api  # Folder-related endpoints
from device_api import device_api  # Device control API endpoints
from treatment_api import treatment_api  # Treatment workflow API
from skana_api import skana_api
from pump_probe_v0_api import pump_probe_v0_api  # Pump-probe V0 emulator API
from pump_probe_vd2_api import pump_probe_vd2_api  # VD2 streak-camera control API
from auth import auth, browser_login, browser_session, configured_users
from auth_account_admin import web_accounts
from websocket_handler import init_socketio  # WebSocket support
from audit_log import install_audit_log
from elyse_supervision_api import elyse_supervision_api
from acq_telemetry_api import acq_telemetry_api
from acq_control_api import api as acq_control_api
from elyse_stop_api import api as elyse_stop_api
from supervision_workspace_api import workspace_api

# Let the explicit SPA catch-all below serve both generated assets and
# index.html. Flask's automatic static rule competes with /<path:path> when its
# URL is empty, while mounting the whole build at /static would incorrectly map
# /static/js/... to build/js/... instead of build/static/js/....
FRONTEND_BUILD_DIR = str(Path(__file__).resolve().parents[1] / 'frontend' / 'build')
app = Flask(__name__, static_folder=None)
configure_security(app)
app.config["PYCONLYSE_REQUIRE_WEB_LOGIN"] = _env_bool("PYCONLYSE_REQUIRE_WEB_LOGIN")
if app.config["PYCONLYSE_REQUIRE_WEB_LOGIN"] and not (
    os.environ.get("PYCONLYSE_AUTH_USERS", "").strip() or os.environ.get("PYCONLYSE_AUTH_USERS_FILE", "").strip()
):
    local_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    os.environ["PYCONLYSE_AUTH_USERS_FILE"] = str(local_data / "Pyconlyse" / "web-accounts.json")
if _env_bool("PYCONLYSE_PRODUCTION", False) or app.config["PYCONLYSE_REQUIRE_WEB_LOGIN"]:
    configured_users(required=True)
app.config["PYCONLYSE_WEB_ACCOUNT_ADMIN"] = bool(
    app.config["PYCONLYSE_REQUIRE_WEB_LOGIN"]
    and _env_bool("PYCONLYSE_WEB_ACCOUNT_ADMIN")
    and os.environ.get("PYCONLYSE_AUTH_USERS_FILE", "").strip()
)
jwt = JWTManager(app)
install_audit_log(app)

# Register blueprints
app.register_blueprint(routes)
app.register_blueprint(folder_api)
app.register_blueprint(device_api)  # Add device API
app.register_blueprint(treatment_api)  # Add treatment API
app.register_blueprint(skana_api)
app.register_blueprint(pump_probe_v0_api)  # Add pump-probe V0 emulator API
app.register_blueprint(pump_probe_vd2_api)
app.register_blueprint(elyse_supervision_api)
app.register_blueprint(acq_telemetry_api)
app.register_blueprint(acq_control_api)
app.register_blueprint(elyse_stop_api)
app.register_blueprint(workspace_api)
if authorization_required() or app.config["PYCONLYSE_REQUIRE_WEB_LOGIN"]:
    from vd2_voice import voice_api
    app.register_blueprint(auth)
    app.register_blueprint(voice_api)
if app.config["PYCONLYSE_WEB_ACCOUNT_ADMIN"]:
    app.register_blueprint(web_accounts)

from supervision_camera_setup import configure_supervision_camera
configure_supervision_camera(app)

# Initialize WebSocket support
socketio = init_socketio(app)

# Route for DS iTest PSU test page
@app.route('/test_ds_itest_psu.html')
def ds_itest_psu_test():
    test_page_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'test_ds_itest_psu.html')
    return send_from_directory(os.path.dirname(test_page_path), 'test_ds_itest_psu.html')

# Route for NETIO PDU test page
@app.route('/test_netio_pdu.html')
def netio_pdu_test():
    from flask import make_response
    test_page_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'test_netio_pdu.html')
    response = make_response(send_from_directory(os.path.dirname(test_page_path), 'test_netio_pdu.html'))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

# Route for OWIS PS90 page
@app.route('/owis_ps90.html')
@app.route('/test_owis_ps90.html')  # backward compatibility
def owis_ps90_page():
    from flask import make_response
    test_page_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'test_owis_ps90.html')
    response = make_response(send_from_directory(os.path.dirname(test_page_path), 'test_owis_ps90.html'))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

# Route for Standa Motors test page
@app.route('/test_standa_motors.html')
def standa_motors_test():
    from flask import make_response
    test_page_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'test_standa_motors.html')
    response = make_response(send_from_directory(os.path.dirname(test_page_path), 'test_standa_motors.html'))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

# Route for Camera API test page
@app.route('/test_camera_api.html')
def camera_api_test():
    from flask import make_response
    test_page_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'test_camera_api.html')
    response = make_response(send_from_directory(os.path.dirname(test_page_path), 'test_camera_api.html'))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

# Route for Basler Camera control page
@app.route('/basler_camera.html')
def basler_camera():
    from flask import make_response
    test_page_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'basler_camera.html')
    response = make_response(send_from_directory(os.path.dirname(test_page_path), 'basler_camera.html'))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

@app.before_request
def require_browser_session():
    if (not app.config["PYCONLYSE_REQUIRE_WEB_LOGIN"] or request.blueprint or
            request.endpoint in {None, "login_page"} or request.path.startswith("/api/")):
        return None
    if request.endpoint == "serve":
        path = request.view_args["path"]
        if path and "." in path and not path.lower().endswith((".html", ".htm")) and os.path.isfile(
            os.path.join(FRONTEND_BUILD_DIR, path)
        ):
            return None
    claims = browser_session()
    if claims is None:
        target = request.full_path if request.query_string else request.path
        response = redirect(url_for("login_page", next=target))
        response.cache_control.no_store = True
        return response
    if claims.get("password_change_required"):
        response = redirect(url_for("web_accounts.change_password"))
        response.cache_control.no_store = True
        return response
    return None


@app.route('/login', methods=['GET', 'POST'])
def login_page():
    if not app.config["PYCONLYSE_REQUIRE_WEB_LOGIN"] and not authorization_required():
        return redirect('/')
    return browser_login()


@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve(path):
    # Block API paths that didn't match a defined endpoint
    if path.startswith("api/"):
        return jsonify({"msg": "API endpoint not found"}), 404
    
    # If it's a static file (has extension) and exists, serve it
    if path != "" and "." in path:
        file_path = os.path.join(FRONTEND_BUILD_DIR, path)
        if os.path.exists(file_path):
            return send_from_directory(FRONTEND_BUILD_DIR, path)
    
    # For all other paths (including React routes), serve index.html with no-cache headers
    from flask import make_response
    response = make_response(send_from_directory(FRONTEND_BUILD_DIR, 'index.html'))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

if __name__ == '__main__':
    # DEVELOPMENT MODE ONLY
    # For production, use start_production.py which sets debug=False
    # Use socketio.run instead of app.run for WebSocket support
    debug = _env_bool('PYCONLYSE_WEB_DEBUG', True)
    # This process has already imported and claimed the durable queue. A
    # reloader child would compete with it for the same database.
    durable_queue = bool(os.environ.get("PYCONLYSE_TREATMENT_STATE_DB", "").strip())
    socketio.run(
        app,
        debug=debug,
        use_reloader=debug and not durable_queue,
        port=int(os.environ.get('PYCONLYSE_WEB_PORT', '5000')),
        host=os.environ.get('PYCONLYSE_WEB_HOST', '127.0.0.1'),
        allow_unsafe_werkzeug=True,
    )
