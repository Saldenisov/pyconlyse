"""Lost-start reconciliation with actual Flask routes. No device or network access."""

import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from flask import Flask, jsonify

from tests._tango_stub import install_tango_stub


class Patch:
    def setitem(self, mapping, key, value):
        mapping[key] = value


install_tango_stub(Patch())
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import pump_probe_vd2_api as vd2
import vd2_paired_api as paired
import vd2_paired_measurement as guided
from vd2_start_receipts import StartReceipts


PREFIX = "/api/pump-probe-vd2/"


@pytest.fixture
def client(monkeypatch):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(vd2.pump_probe_vd2_api)
    monkeypatch.setattr(vd2, "_paired_measurement", guided.PairedMeasurement())
    monkeypatch.setattr(vd2, "_paired_acquisition", SimpleNamespace(status=lambda: {"active": False}))
    monkeypatch.setattr(vd2, "authorization_required", lambda: False)
    monkeypatch.setattr(vd2, "DeviceProxy", lambda *_: pytest.fail("unexpected hardware access"))
    return app.test_client()


def test_paired_request_can_be_reconciled_without_replaying_start(client, monkeypatch, tmp_path):
    key = uuid4().hex
    start = PREFIX + "paired/measurement/start"
    lookup = PREFIX + "paired/measurement/request/" + key
    body = {"request_id": key, "reference_calibration_key": "b" * 64, "bruit_frames": 10}
    calls = []

    def start_dark(api, plan, frames, **kwargs):
        calls.append(plan)
        assert client.get(lookup).json == dict(success=True, status="pending", job_id=None)
        return plan, "dark"

    plan = paired.PairedRequest(str(tmp_path), "sample", "latest", "fixed", True, 50, None,
                                "external_rising", None, band=SimpleNamespace(monitor_rows=30, monitor_start=0))
    proxy = SimpleNamespace(GetState=lambda: '{"time_range":"1 us"}', set_timeout_millis=lambda _: None)
    monkeypatch.setattr(vd2, "_measurement_protocol", SimpleNamespace(status=lambda: {
        "status": "idle", "acquisition_active": False, "acquisition_phase": "idle"}))
    monkeypatch.setattr(vd2, "VD2_COORDINATOR_DEVICE", "fake")
    monkeypatch.setattr(vd2, "DeviceProxy", lambda *_: proxy)
    monkeypatch.setattr(vd2, "_flash_lamp", SimpleNamespace(target="fake"))
    monkeypatch.setattr(paired, "require_paired_operate", lambda *_: None)
    monkeypatch.setattr(paired.PairedRequest, "from_payload", staticmethod(lambda *_: plan))
    monkeypatch.setattr(guided, "_start_bruit", start_dark)
    assert client.get(lookup).json["status"] == "unknown"
    response = client.post(start, json=body)
    assert response.status_code == 202, response.json
    job = response.json["measurement"]["job_id"]
    assert client.get(lookup).json == dict(success=True, status="accepted", job_id=job)
    assert "no-store" in client.get(lookup).headers["Cache-Control"]
    assert client.get(PREFIX + "protocol/state").json["paired_measurement"]["request_id"] == key
    assert client.get(PREFIX + "protocol/request/" + key).json["status"] == "unknown"
    assert client.post(start, json={**body, "bruit_frames": 20}).status_code == 409
    assert client.get(lookup).json["job_id"] == job
    assert len(calls) == 1


@pytest.mark.parametrize("bad", [None, False, 10, "A" * 32, "1" * 33, ["abc"]])
@pytest.mark.parametrize("path", ["protocol/start", "paired/measurement/start"])
def test_bad_keys_are_rejected_before_hardware(client, path, bad):
    assert client.post(PREFIX + path, json={"request_id": bad}).status_code == 400


def test_protocol_request_challenge_and_reply_loss(client, monkeypatch):
    key = uuid4().hex
    lookup = PREFIX + "protocol/request/" + key
    calls = []

    def handler():
        calls.append(True)
        if len(calls) == 1:
            return jsonify(success=False), 428
        return jsonify(success=True, job_id="phase")

    monkeypatch.setattr(vd2, "_start_phase", handler)
    def post():
        return client.post(PREFIX + "protocol/start", json={"request_id": key})

    assert post().status_code == 428
    assert client.get(lookup).json["status"] == "unknown"
    assert post().status_code == 200
    assert client.get(lookup).json == dict(success=True, status="accepted", job_id="phase")
    assert post().status_code == 409
    assert len(calls) == 2


def test_bounded_history_never_confuses_failure_with_rejection():
    app = Flask(__name__)
    history = StartReceipts(limit=2)

    @app.post("/")
    @history.track("protocol")
    def start():
        raise RuntimeError("no response")

    app.testing = True
    client = app.test_client()
    for i in range(3):
        with pytest.raises(RuntimeError, match="no response"):
            client.post("/", json={"request_id": f"{i:032x}"})
    assert len(history._recent) == 2
    assert client.post("/", json={"request_id": f"{2:032x}"}).status_code == 409
    with app.app_context():
        assert history.lookup("protocol", f"{2:032x}").json["status"] == "unknown"
