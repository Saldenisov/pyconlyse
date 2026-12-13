"""Readout conversion and session boundaries using the isolated Socket.IO fixture."""

import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from tests.web import test_websocket_handler_contracts as fixtures


FakeDevice = fixtures.FakeDevice
handler = fixtures.handler


@pytest.mark.parametrize("device, attributes, expected", [
    (
        "test/owis",
        {"states": "{'1': <DevState.ON: 6>, '2': 0}", "positions": "{'2':'4.25'}"},
        {"states": {1: 6, 2: 0}, "positions": {2: 4.25}},
    ),
    (
        "test/ps90",
        {"states": "malformed", "positions": "{'1': -0.5}"},
        {"states": {}, "positions": {1: -0.5}},
    ),
    ("test/owis", {"states": "", "positions": "[]"}, {"states": {}, "positions": {}}),
    (
        "test/standa",
        {"Position": -2, "Velocity": 1.5, "IsMoving": True},
        {"position": -2, "velocity": 1.5, "is_moving": True},
    ),
    (
        "test/basler", {"ExposureTime": 15, "AcquisitionStatus": "idle"},
        {"exposure_time": 15, "acquisition_status": "idle"},
    ),
    (
        "test/netio",
        {"ids": [None, "7"], "names": ["", "Sample"], "states": ["on", 0]},
        {"outputs": [{"id": 1, "name": "Output 1", "state": 1},
                     {"id": 7, "name": "Sample", "state": 0}]},
    ),
    (
        "test/itest",
        {"CurrentSetpoint": "1.25", "MeasuredCurrent": "1.2", "MeasuredVoltage": float("inf")},
        {"current_setpoint": 1.25, "measured_current": 1.2, "measured_voltage": None},
    ),
])
def test_one_shot_read_is_normalized_and_scoped_to_caller(handler, monkeypatch, device, attributes, expected):
    socket = handler.init_socketio(object())
    handler.request.sid = "one"
    read = Mock(return_value=FakeDevice(attributes))
    monkeypatch.setattr(handler.monitor, "get_device", read)
    socket.handlers["get_device_status"]({"device": device})
    read.assert_called_once_with(device)
    [(event, payload, room)] = socket.emitted
    assert (event, room, payload["device"]) == ("device_update", "one", device)
    assert {name: payload[name] for name in expected} == expected
    json.dumps(payload, allow_nan=False)
    assert not handler.monitoring_rooms


def test_invalid_output_name_is_reported_without_publishing_a_partial_table(handler, monkeypatch):
    class InvalidName:
        def __str__(self):
            raise ValueError("invalid output label")

    socket = handler.init_socketio(object())
    device = FakeDevice({"ids": [1], "names": [InvalidName()], "states": [0]})
    monkeypatch.setattr(handler.monitor, "get_device", lambda name: device)
    handler.monitor.monitor_device("test/netio", "room")
    [(event, payload, room)] = socket.emitted
    assert (event, room) == ("device_update", "room")
    assert payload["attribute_error"] == "invalid output label"
    assert "outputs" not in payload


@pytest.mark.parametrize("event", ["get_device_status", "subscribe_device", "unsubscribe_device"])
def test_invalid_client_messages_do_not_create_monitors(handler, monkeypatch, event):
    socket = handler.init_socketio(object())
    emit = Mock()
    monkeypatch.setattr(handler, "emit", emit)
    monitor = Mock()
    monkeypatch.setattr(handler, "monitor", monitor)
    socket.handlers[event]({})
    socket.handlers[event](None)
    assert emit.call_args_list[0] == call("error", {"message": "Device name required"})
    assert emit.call_count == 2
    assert emit.call_args.args[0] == "error"
    assert emit.call_args.args[1]["message"]
    assert monitor.mock_calls == []
    assert not handler.client_subscriptions and not handler.device_subscriptions


@pytest.mark.parametrize("token_data, roles", [
    ({"sub": "observer", "roles": ["viewer"]}, ["viewer"]),
    ({"sub": "observer", "roles": "viewer"}, []),
    ({"sub": "observer"}, []),
])
def test_audit_subject_and_roles_only_come_from_decoded_cookie(handler, monkeypatch, token_data, roles):
    monkeypatch.setattr(handler, "authorization_required", lambda: True)
    handler.request.cookies = {"access_token_cookie": "test-cookie"}
    decode = Mock(return_value=token_data)
    monkeypatch.setattr(handler, "decode_token", decode)
    recorder = Mock()
    monkeypatch.setitem(sys.modules, "audit_log", SimpleNamespace(record_websocket_mutation=recorder))
    handler._record_websocket_mutation(subject=handler._socket_subject(), roles=handler._socket_roles())
    recorder.assert_called_once_with(subject="observer", roles=roles)
    assert decode.call_args_list == [call("test-cookie")] * 2


@pytest.mark.parametrize("claims", [None, {}, {"sub": ""}, {"sub": 1}])
def test_missing_subject_rejects_an_otherwise_decoded_cookie(handler, monkeypatch, claims):
    monkeypatch.setattr(handler, "authorization_required", lambda: True)
    handler.request.cookies = {"access_token_cookie": "test-cookie"}
    monkeypatch.setattr(handler, "decode_token", lambda token: claims)
    with pytest.raises(handler.AuthorizationError, match="not authorized"):
        handler._socket_subject()


def test_no_cookie_context_or_scope_does_not_invent_roles(handler, monkeypatch):
    class MissingContext:
        @property
        def config(self):
            raise RuntimeError("no app context")

    monkeypatch.setattr(handler, "current_app", MissingContext())
    monkeypatch.setattr(handler, "authorization_required", lambda: False)
    assert handler._socket_roles() == []
    monkeypatch.setattr(handler, "authorization_required", lambda: True)
    assert handler._jwt_access_cookie_name() == "access_token_cookie"
    assert handler._socket_roles() == []
    assert handler._command_error_identifiers(None) == ("unknown", "unknown")


def test_unknown_unsubscribe_never_removes_another_clients_room(handler):
    handler.client_subscriptions["owner"] = {"test/camera"}
    room, removed = handler._remove_subscription("other", "test/camera")
    assert room == handler._room_id("test/camera")
    assert removed is False
    assert handler.client_subscriptions == {"owner": {"test/camera"}}


def test_monitor_stops_mid_batch_when_its_room_is_replaced(handler, monkeypatch):
    room = {"devices": ["sample1", "sample2"], "generation": 1, "active": True}
    handler.monitoring_rooms["room"] = room
    calls = []

    def replace(name, room_id):
        if calls:
            pytest.fail("the old monitor read another device after replacement")
        calls.append((name, room_id))
        room["generation"] = 2

    def tick(delay):
        if clock.sleep.call_count > 1:
            pytest.fail("the old monitor did not exit after its generation changed")

    clock = Mock()
    clock.sleep.side_effect = tick
    monkeypatch.setattr(handler, "time", clock)
    monkeypatch.setattr(handler.monitor, "monitor_device", replace)
    handler.monitor.monitoring_loop("room")
    assert calls == [("sample1", "room")]
    clock.sleep.assert_called_once_with(1)


@pytest.fixture
def verified_audit(handler, monkeypatch):
    handler.request.cookies = {"access_token_cookie": "test-cookie"}
    monkeypatch.setattr(handler, "authorization_required", lambda: True)
    monkeypatch.setattr(handler, "decode_token", lambda token: {"sub": "observer", "roles": ["viewer"]})
    audit = Mock()
    monkeypatch.setitem(sys.modules, "audit_log", SimpleNamespace(
        websocket_browser_actor=lambda: pytest.fail("unexpected identity fallback"),
        record_websocket_mutation=audit,
    ))
    monkeypatch.setattr(handler.monitor, "get_device", lambda name: pytest.fail("unexpected proxy lookup"))
    return audit


@pytest.mark.parametrize("payload", [
    None, {"device": "sim", "command": "status", "role": "guest"},
    {"device": " ", "command": "status"},
])
def test_invalid_envelope_is_audited_for_a_verified_subject(handler, monkeypatch, payload, verified_audit):
    socket = handler.init_socketio(object())
    audit = verified_audit
    emit = Mock()
    monkeypatch.setattr(handler, "emit", emit)
    socket.handlers["execute_command"](payload)
    assert emit.call_args.args[0] == "command_error"
    assert emit.call_args.args[1]["status"] == 409
    audit.assert_called_once()
    assert audit.call_args.kwargs["subject"] == "observer"
    assert audit.call_args.kwargs["roles"] == ["viewer"]
    assert audit.call_args.kwargs["status_code"] == 409


def test_unavailable_policy_backend_records_failure_before_dispatch(handler, monkeypatch, verified_audit):
    socket = handler.init_socketio(object())
    audit = verified_audit
    monkeypatch.setattr(handler, "emit", Mock())
    monkeypatch.setattr(handler, "authorize_runtime_operation", Mock(side_effect=RuntimeError("policy unavailable")))
    socket.handlers["execute_command"]({"device": "sim", "command": "status"})
    audit.assert_called_once()
    assert audit.call_args.kwargs["status_code"] == 500
    assert audit.call_args.kwargs["error"] == "policy unavailable"
