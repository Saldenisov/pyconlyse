import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask, jsonify
from tests._tango_stub import install_tango_stub

class CollectionPatch:
    def setitem(self, mapping, key, value):
        mapping[key] = value
install_tango_stub(CollectionPatch())
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import pump_probe_vd2_api as vd2


@pytest.fixture
def client(monkeypatch):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(vd2.pump_probe_vd2_api)
    monkeypatch.setattr(vd2, "_measurement_protocol", SimpleNamespace(status=lambda: {"status": "idle"}))
    return app.test_client()


class Proxy:
    def __init__(self, status="idle", mismatch=False):
        self.values = {"RecurFilter2": "0", "RecurNumber2": "2"}
        self.writes = []
        self.status = status
        self.mismatch = mismatch

    def command_inout(self, command, query):
        assert command == "ExecuteRaw"
        if query == "AcqStatus()":
            return "0,AcqStatus," + self.status
        name, args = query[:-1].split("(", 1)
        parts = args.split(",")
        assert parts[0] == "Live" and parts[1] in self.values
        if name == "CamParamSet":
            self.writes.append(query)
            if not self.mismatch:
                self.values[parts[1]] = parts[2]
            return "0,CamParamSet"
        assert name == "CamParamGet"
        return "0,CamParamGet," + self.values[parts[1]]


def test_get_reads_software_rolling_average_without_writes(client, monkeypatch):
    proxy = Proxy()
    monkeypatch.setattr(vd2, "_proxy", lambda: proxy)
    response = client.get("/api/pump-probe-vd2/live/rolling-average")
    assert response.json == {"success": True, "enabled": False, "frames": 2}
    assert proxy.writes == []


@pytest.mark.parametrize("status", ["idle", "busy,Live"])
def test_apply_verifies_live_number_before_enabling_filter(client, monkeypatch, status):
    proxy = Proxy(status)
    monkeypatch.setattr(vd2, "_proxy", lambda: proxy)
    monkeypatch.setattr(vd2, "_approval_or_response", lambda *args: None)
    response = client.post("/api/pump-probe-vd2/live/rolling-average", json={"enabled": True, "frames": 10})
    assert response.json == {"success": True, "enabled": True, "frames": 10}
    assert proxy.writes == ["CamParamSet(Live,RecurNumber2,10)", "CamParamSet(Live,RecurFilter2,1)"]


def test_denial_precedes_proxy_and_binds_exact_live_commands(client, monkeypatch):
    monkeypatch.setattr(vd2, "_proxy", lambda: pytest.fail("hardware before authorization"))
    plans = []
    def deny(**plan):
        plans.append(plan)
        return jsonify({"success": False}), 428
    monkeypatch.setattr(vd2, "require_http_hardware", deny)
    response = client.post("/api/pump-probe-vd2/live/rolling-average", json={"enabled": True, "frames": 10})
    assert response.status_code == 428
    assert plans[0]["args"]["commands"] == ["CamParamSet(Live,RecurNumber2,10)", "CamParamSet(Live,RecurFilter2,1)"]
    assert plans[0]["targets"] == [{"device": vd2.STREAK_DEVICE, "command": "ExecuteRaw"}]


@pytest.mark.parametrize("frames", [1, 256, 2.5, True, "10"])
def test_invalid_values_are_rejected_without_hardware(client, monkeypatch, frames):
    monkeypatch.setattr(vd2, "_proxy", lambda: pytest.fail("invalid value reached hardware"))
    assert client.post("/api/pump-probe-vd2/live/rolling-average", json={"enabled": True, "frames": frames}).status_code == 400


def test_non_live_acquisition_is_not_reconfigured(client, monkeypatch):
    proxy = Proxy("busy,Acquire")
    monkeypatch.setattr(vd2, "_proxy", lambda: proxy)
    monkeypatch.setattr(vd2, "_approval_or_response", lambda *args: None)
    assert client.post("/api/pump-probe-vd2/live/rolling-average", json={"enabled": True, "frames": 10}).status_code == 503
    assert proxy.writes == []


def test_failed_readback_does_not_enable_filter_or_retry(client, monkeypatch):
    proxy = Proxy(mismatch=True)
    monkeypatch.setattr(vd2, "_proxy", lambda: proxy)
    monkeypatch.setattr(vd2, "_approval_or_response", lambda *args: None)
    response = client.post("/api/pump-probe-vd2/live/rolling-average", json={"enabled": True, "frames": 10})
    assert response.status_code == 503
    assert proxy.writes == ["CamParamSet(Live,RecurNumber2,10)"]


@pytest.mark.parametrize("phase", ["acquiring", "saving", "processing"])
def test_his_recording_is_not_modified(client, monkeypatch, phase):
    monkeypatch.setattr(vd2, "_measurement_protocol", SimpleNamespace(status=lambda: {"status": phase}))
    monkeypatch.setattr(vd2, "_proxy", lambda: pytest.fail("must not modify active HIS acquisition"))
    monkeypatch.setattr(vd2, "_approval_or_response", lambda *args: None)
    assert client.post("/api/pump-probe-vd2/live/rolling-average", json={"enabled": True, "frames": 10}).status_code == 503


@pytest.fixture
def restore(monkeypatch):
    proxy = Proxy()
    events = []
    original = proxy.command_inout

    def trace(command, query):
        events.append(query)
        return original(command, query)

    proxy.command_inout = trace
    proxy.set_timeout_millis = lambda ms: None
    monkeypatch.setattr(vd2, "_live_average_readback", None)
    monkeypatch.setattr(vd2, "_alignment_axes", None)
    monkeypatch.setattr(vd2, "_initialize_experiment", lambda steps: {})
    monkeypatch.setattr(vd2, "_proxy", lambda: proxy)
    monkeypatch.setattr(vd2, "_assert_preparation_idle", lambda camera: None)
    monkeypatch.setattr(vd2, "_progress", lambda *args, **kwargs: None)
    monkeypatch.setattr(vd2, "_restore_readback", lambda camera, name: settings[name])
    monkeypatch.setattr(vd2, "DeviceProxy", lambda name: SimpleNamespace(set_timeout_millis=lambda ms: None))
    monkeypatch.setattr(vd2, "verify_timing", lambda dg, profile: events.append("verify_timing"))
    monkeypatch.setattr(vd2, "_verify_vd2_timing_ready", lambda camera: None)
    monkeypatch.setattr(vd2, "_snapshot", lambda camera: {})
    settings = {"time_range": "1 us", "streak_mode": "Operate"}

    def initialize(average):
        settings["rolling_average"] = average
        return vd2._initialize_with_restore("previous", {"settings": settings})

    return proxy, events, initialize


@pytest.mark.parametrize("enabled, frames", [(False, 2), (True, 2), (False, 255), (True, 255)])
def test_restore_skips_matching_values_and_verifies_before_next_write(restore, enabled, frames):
    proxy, events, initialize = restore
    requested = {"enabled": enabled, "frames": frames}
    initialize(requested)
    expected = []
    for key, current, target in [("RecurNumber2", 2, frames), ("RecurFilter2", 0, int(enabled))]:
        read = f"CamParamGet(Live,{key})"
        expected.append(read)
        if current != target:
            expected.extend([f"CamParamSet(Live,{key},{target})", read])
    assert events == expected + [
        "CamParamGet(Live,RecurFilter2)", "CamParamGet(Live,RecurNumber2)", "verify_timing"
    ]
    assert vd2._live_average_readback == requested


def test_restore_readback_mismatch_stops_before_filter_and_dg645(restore):
    proxy, events, initialize = restore
    proxy.mismatch = True
    with pytest.raises(vd2.PreparationFailure, match="Cannot verify restored RecurNumber2"):
        initialize({"enabled": True, "frames": 10})
    assert proxy.writes == ["CamParamSet(Live,RecurNumber2,10)"]
    assert "verify_timing" not in events
    assert vd2._live_average_readback is None


@pytest.mark.parametrize("value", [{"enabled": 1, "frames": 10}, {"enabled": True, "frames": 2.0},
                                  {"enabled": False, "frames": 256}, {"enabled": False, "frames": 1}])
def test_bad_live_average_rejected_for_manual_requests_and_saved_settings(client, monkeypatch, value):
    from vd2_recovery import validate_settings

    monkeypatch.setattr(vd2, "_proxy", lambda: pytest.fail("invalid value reached hardware"))
    assert client.post("/api/pump-probe-vd2/live/rolling-average", json=value).status_code == 400
    with pytest.raises(ValueError, match="Invalid saved rolling average"):
        validate_settings({"time_range": "1 us", "streak_mode": "Operate", "rolling_average": value})
