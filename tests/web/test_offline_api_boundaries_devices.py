from importlib import import_module, util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
import pytest


BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"


@pytest.fixture
def device_api(monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND))
    spec = util.spec_from_file_location("offline_device_api", BACKEND / "device_api.py")
    module = util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def test_debug_monitor_reports_scheduler_failure_after_authentication(device_api, monkeypatch):
    monitor_device = Mock(side_effect=RuntimeError("scheduler is closing"))
    websocket = ModuleType("websocket_handler")
    websocket.monitor = SimpleNamespace(monitor_device=monitor_device)
    monkeypatch.setitem(sys.modules, "websocket_handler", websocket)
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "1")
    app = Flask(__name__)
    app.config.update(TESTING=True, JWT_SECRET_KEY="test fixture signing key " * 2)
    JWTManager(app)
    app.register_blueprint(device_api.device_api)
    with app.app_context():
        token = create_access_token(identity="offline-operator")
    client = app.test_client()
    path = "/api/debug/monitor/synthetic/camera/one"

    assert client.post(path).status_code == 401
    monitor_device.assert_not_called()

    response = client.post(path, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 500
    assert response.get_json() == {"error": "scheduler is closing", "success": False}
    monitor_device.assert_called_once_with("synthetic/camera/one", "debug_room")


def test_device_api_handler_formats_unexpected_blueprint_error(device_api):
    @device_api.device_api.get("/api/offline-error")
    def fixture_failure():
        raise RuntimeError("synthetic request failure")

    app = Flask(__name__)
    app.register_blueprint(device_api.device_api)

    response = app.test_client().get("/api/offline-error")

    assert response.status_code == 500
    payload = response.get_json()
    assert payload["success"] is False
    assert payload["error"] == "synthetic request failure"
    assert payload["traceback"].endswith("RuntimeError: synthetic request failure\n")


def test_snapshot_fetches_only_missing_metadata_with_explicit_proxy_target(device_api, monkeypatch):
    identifier = "tango://test.invalid:1/synthetic/camera/one"
    proxy = SimpleNamespace(
        state=Mock(return_value="ON"),
        info=Mock(return_value=SimpleNamespace(dev_class="Camera", server_id="alternate/id")),
    )
    create_proxy = Mock(return_value=proxy)
    monkeypatch.setattr(device_api.tango_gateway, "create_device_proxy", create_proxy)

    assert device_api._read_device_snapshot(identifier, "verified/id", None) == (
        "ON", "verified/id", "Camera",
    )
    assert device_api._read_device_snapshot(identifier, None, "VerifiedClass") == (
        "ON", "alternate/id", "VerifiedClass",
    )
    create_proxy.assert_called_once_with(identifier)
    assert proxy.info.call_count == 2


def test_metadata_reads_report_item_failures_without_aborting_siblings(device_api, monkeypatch):
    database = SimpleNamespace(
        get_device_property_list=Mock(return_value=["expired_property", "existing_property"]),
        get_device_property=Mock(
            side_effect=[RuntimeError("property unavailable"), {"existing_property": ["configured"]}],
        ),
    )
    monkeypatch.setattr(device_api.tango_gateway, "create_database", lambda: database)
    proxy = SimpleNamespace(
        get_attribute_list=Mock(return_value=["broken_attr", "working_attr"]),
        read_attribute=Mock(
            side_effect=[
                RuntimeError("attribute unavailable"),
                SimpleNamespace(value=42, quality="ATTR_VALID"),
            ],
        ),
        get_attribute_config=Mock(
            return_value=SimpleNamespace(writable=device_api.tango.AttrWriteType.READ, data_type="int"),
        ),
        get_command_list=Mock(return_value=["broken_cmd", "working_cmd"]),
        get_command_config=Mock(
            side_effect=[
                RuntimeError("command config unavailable"),
                SimpleNamespace(
                    in_type="Void", out_type="Int", in_type_desc="none", out_type_desc="value",
                ),
            ],
        ),
    )
    manager = device_api.DeviceManager

    assert manager.get_device_properties("synthetic/camera/one") == {
        "expired_property": {"error": "property unavailable"},
        "existing_property": ["configured"],
    }
    assert manager.get_device_attributes(proxy) == {
        "broken_attr": {"error": "attribute unavailable"},
        "working_attr": {
            "value": 42, "quality": "ATTR_VALID", "timestamp": None, "writable": False,
            "data_type": "int", "unit": "", "description": "",
        },
    }
    assert manager.get_device_commands(proxy) == {
        "broken_cmd": {"error": "command config unavailable"},
        "working_cmd": {"in_type": "Void", "out_type": "Int", "in_type_desc": "none", "out_type_desc": "value"},
    }
    proxy.get_attribute_config.assert_called_once_with("working_attr")
    assert proxy.get_command_config.call_args_list == [call("broken_cmd"), call("working_cmd")]


@pytest.fixture
def snapshot_class(monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND))
    return import_module("device_snapshot_service").DeviceSnapshotService


def test_background_refresh_failure_releases_reservation(snapshot_class, caplog):
    factory = Mock(side_effect=[RuntimeError("discovery error"), SimpleNamespace(get_device_exported=lambda _: [])])
    worker = SimpleNamespace(start=Mock())
    create_thread = Mock(return_value=worker)
    service = snapshot_class(factory, Mock(), thread_factory=create_thread)
    cache_key = (True, True, True)

    assert service.schedule_refresh(cache_key) is True
    assert service.schedule_refresh(cache_key) is False
    queued = create_thread.call_args.kwargs
    queued["target"](*queued["args"])

    assert "Tango device snapshot refresh failed" in caplog.text
    result = service.get_snapshot(*cache_key)
    assert result == {"devices": [], "cached": False, "probe_state": True}
    assert factory.call_count == 2


def test_refresh_start_cancellation_releases_reservation_and_propagates(snapshot_class):
    class CancelledStartup(BaseException):
        pass

    worker = SimpleNamespace(start=Mock(side_effect=CancelledStartup("cancelled start")))
    database = SimpleNamespace(get_device_exported=Mock(return_value=[]))
    service = snapshot_class(lambda: database, Mock(), thread_factory=lambda **_kwargs: worker)
    cache_key = (True, False, False)

    with pytest.raises(CancelledStartup, match="cancelled start"):
        service.schedule_refresh(cache_key)

    assert service.get_snapshot(*cache_key)["devices"] == []
    database.get_device_exported.assert_called_once_with("*")


def test_monitor_logs_collection_failure_and_waits_for_next_cycle(snapshot_class, monkeypatch, caplog):
    worker = SimpleNamespace(start=Mock(), is_alive=Mock(return_value=False), join=Mock())
    create_thread = Mock(return_value=worker)
    factory = Mock(side_effect=RuntimeError("discovery is temporarily unavailable"))
    service = snapshot_class(factory, Mock(), thread_factory=create_thread)

    assert service.start_monitor(interval_s=0.1) is True
    started = create_thread.call_args.kwargs
    interval, stop = started["args"]
    wait = Mock(side_effect=lambda _interval: stop.set())
    monkeypatch.setattr(stop, "wait", wait)
    started["target"](*started["args"])

    assert "Tango device snapshot monitor refresh failed" in caplog.text
    factory.assert_called_once_with()
    wait.assert_called_once_with(5.0)
    assert interval == 5.0
    assert service.stop_monitor() is True
    worker.join.assert_called_once_with(2.0)


@pytest.mark.parametrize("timeout", [-1, float("inf")])
def test_monitor_stop_rejects_invalid_deadline(snapshot_class, timeout):
    factory = Mock()
    service = snapshot_class(Mock(), Mock(), thread_factory=factory)

    with pytest.raises(ValueError, match="timeout must be finite and nonnegative"):
        service.stop_monitor(timeout)

    factory.assert_not_called()
