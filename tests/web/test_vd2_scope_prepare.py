"""Exercise WS10 bring-up without network or real VD2 operations."""
import json
from copy import deepcopy
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from DeviceServers.instruments.lecroy.vd2_profile import CHANNELS, DEVICE, PROFILE, SERIAL, SERVER, prepare
from web.backend import vd2_scope_prepare as boot


def settings():
    return dict(PROFILE, channels=deepcopy(CHANNELS), id="LECROY,WS10," + SERIAL + ",8.5.1")


def device():
    scope = Mock(identity=settings()["id"])
    scope.settings.return_value = settings()
    scope.number.return_value = 1000
    scope.read.side_effect = {"SCLK": "INT", "SEQ": "OFF,10,1E+3 SAMPLE"}.__getitem__
    return scope


def test_correct_settings_and_unexpected_load_do_not_write():
    scope = device()
    assert prepare(scope) == settings()
    scope.settings.return_value["channels"]["C1"]["coupling"] = "D1M"
    with pytest.raises(ValueError, match="C1 coupling"):
        prepare(scope)
    scope.identity = "LECROY,WS10,OTHER,8"
    with pytest.raises(ValueError, match="identity"):
        prepare(scope)
    scope.set_mode.assert_not_called()
    scope._send.assert_not_called()


def test_restore_profile_and_verify():
    scope = device()
    wrong = settings()
    wrong["channels"]["C3"]["enabled"] = True
    wrong["channels"]["C2"]["volts_div"] = 1.
    wrong["mode"] = "AUTO"
    scope.settings.side_effect = [wrong, settings()]
    scope.number.side_effect = [500000, 1000]
    assert prepare(scope) == settings()
    scope.set_trace.assert_called_once_with("C3", "OFF")
    scope.set_number.assert_any_call("VDIV", .255, "C2")
    scope.set_number.assert_any_call("TRDL", -8.52e-6)
    scope._send.assert_called_with("MSIZ 1000")
    assert scope.set_mode.call_args_list == [call("STOP"), call("NORM")]


def test_wrong_final_trigger_stops():
    scope = device()
    scope.settings.return_value["trigger_level_v"] = 2.
    with pytest.raises(RuntimeError, match="trigger_level_v"):
        prepare(scope)
    scope.set_mode.assert_called_with("STOP")


def test_checks_overlap_and_settings_are_applied_last():
    checked, prepared = Event(), Event()
    def optics(steps, **kwargs):
        assert checked.wait(2)
        prepared.set()
        return {"device": 1}

    def command(key):
        if key == "Reconnect":
            checked.set()
            return settings()["id"]
        assert key == "PrepareVD2" and prepared.is_set()
        return json.dumps(settings())

    scope = Mock()
    scope.command_inout.side_effect = command
    api = SimpleNamespace(_progress=Mock(), _initialize_equipment=optics)
    result = boot.initialize_with_scope(api, lambda *args: scope, [], {})
    assert result["wavesurfer_ready"] and result["device"] == 1


def test_failed_optics_never_configures_scope():
    scope = Mock()
    api = Mock()
    api._initialize_equipment.side_effect = RuntimeError("optics failed")
    with pytest.raises(RuntimeError, match="optics failed"):
        boot.initialize_with_scope(api, lambda *args: scope, [], {})
    assert call("PrepareVD2") not in scope.command_inout.call_args_list


def test_timeout_warns_and_preserves_equipment_result(monkeypatch):
    monkeypatch.setattr(boot, "BOOT_SECONDS", 0)
    api = Mock()
    api._initialize_equipment.return_value = {"warnings": ["old"], "device": 2}
    result = boot.initialize_with_scope(api, Mock(), [], {})
    assert not result["wavesurfer_ready"] and result["device"] == 2
    assert result["warnings"][0] == "old" and "Auto will check again" in result["warnings"][1]


def test_starter_only_starts_missing_server_once(monkeypatch):
    monkeypatch.setattr(boot, "CHECK_SECONDS", .001)
    starter, scope = Mock(), Mock()
    starter.command_inout.return_value = []
    scope.ping.side_effect = [OSError(), OSError(), 5]
    scope.command_inout.return_value = settings()["id"]
    boot._ready(lambda name, timeout: scope if name == DEVICE else starter, boot.monotonic() + 1, Event())
    assert starter.command_inout.call_args_list == [call("DevGetRunningServers", True), call("DevStart", SERVER)]
