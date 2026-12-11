"""Telemetry HTTP reads only a fake fixed Tango receiver; no hardware/network."""

import importlib
from io import BytesIO
import json
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
api = importlib.import_module("acq_telemetry_api")
URL = "/api/elyse/acquisition/telemetry"


def snapshot():
    return dict(
        source="copied_labview_telemetry",
        hardware_writes=False,
        storage_mode="ram_latest",
        receiver_session="receiver-1",
        received_this_process=12,
        duplicate_receipts=0,
        history_available=False,
        physical_measurements_verified=False,
        publications={
            name: dict(
                data=[1.5, False],
                lv_type={"type": "LvVariant"},
                error=dict(status=False, code=0, source=""),
                age_seconds=0.2,
                stale=False,
                sequence=18,
            )
            for name in api.BANKS
        },
    )


@pytest.fixture
def setup_api(monkeypatch, tmp_path):
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "false")
    monkeypatch.setenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", "false")
    app = Flask(__name__)
    app.config.update(TESTING=True, JWT_SECRET_KEY="test-only-telemetry-read-secret")
    app.config['ELYSE_WORKSPACE_DB'] = str(tmp_path / 'workspace.sqlite3')
    JWTManager(app)
    app.register_blueprint(api.acq_telemetry_api)
    calls = []
    content = snapshot()

    class Proxy:
        def set_timeout_millis(self, timeout):
            calls.append(("timeout", timeout))

        def read_attributes(self, names):
            calls.append(("read", names))
            return [
                SimpleNamespace(has_failed=False, value="ON"),
                SimpleNamespace(has_failed=False, value=json.dumps(content)),
            ]

    def factory(name):
        calls.append(("proxy", name))
        return Proxy()

    monkeypatch.setattr(api.tango_gateway, "create_device_proxy", factory)
    return app, content, calls


def test_fixed_receiver_read_no_write_or_device_selection(setup_api):
    app, _, calls = setup_api
    response = app.test_client().get(URL + "?device=other/device/unsafe")
    data = response.json
    assert response.status_code == 200
    assert calls == [
        ("proxy", api.DEVICE),
        ("timeout", 1500),
        ("read", ["State", "telemetry_json"]),
    ]
    assert data["quality"] == "FRESH"
    assert len(data["snapshot"]["publications"]) == 27
    assert data["execution_allowed"] is False and data["hardware_writes"] is False
    assert response.headers["Cache-Control"] == "no-store"


def test_concurrent_watchdog_and_cooling_reads_share_only_the_inflight_snapshot(setup_api, monkeypatch):
    from legacy.xp_acq_agent.elyse_agent.cooling_safety import CoolingSafety
    app, content, calls = setup_api
    content["cooling_safety"] = CoolingSafety().snapshot()
    opened, joined, release = Event(), Event(), Event()
    factory = api.tango_gateway.create_device_proxy

    class ObservedFuture(Future):
        def result(self, timeout=None):
            joined.set()
            return super().result(timeout)

    def slow_factory(name):
        device = factory(name)
        read = device.read_attributes
        def blocking_read(names):
            opened.set()
            assert release.wait(2)
            return read(names)
        device.read_attributes = blocking_read
        return device

    monkeypatch.setattr(api, "Future", ObservedFuture)
    monkeypatch.setattr(api.tango_gateway, "create_device_proxy", slow_factory)
    def get(path):
        return app.test_client().get(path).status_code

    with ThreadPoolExecutor(max_workers=2) as workers:
        watchdog = workers.submit(get, URL)
        try:
            assert opened.wait(1)
            cooling = workers.submit(get, URL + "/cooling")
            assert joined.wait(1)
        finally:
            release.set()
        assert watchdog.result() == cooling.result() == 200
    assert calls.count(("read", ["State", "telemetry_json"])) == 1

    assert get(URL) == 200
    assert calls.count(("read", ["State", "telemetry_json"])) == 2


def test_cooling_endpoint_is_read_only_and_exposes_server_journal(setup_api):
    from legacy.xp_acq_agent.elyse_agent.cooling_safety import CoolingSafety
    app, content, calls = setup_api
    content["cooling_safety"] = CoolingSafety().snapshot()
    response = app.test_client().get(URL + "/cooling")
    assert response.status_code == 200
    assert response.json["cooling_safety"]["timeout_seconds"] == 120
    assert response.json["cooling_safety"]["automatic_stop_available"] is False
    assert calls[-1] == ("read", ["State", "telemetry_json"])
    calls.clear()
    assert app.test_client().post(URL + "/cooling", json={"reset": True}).status_code == 405
    assert calls == []


def test_read_only_receiver_cannot_claim_automatic_shutdown(setup_api):
    from legacy.xp_acq_agent.elyse_agent.cooling_safety import CoolingSafety
    app, content, _ = setup_api
    content["cooling_safety"] = CoolingSafety().snapshot()
    content["cooling_safety"]["automatic_stop_available"] = True
    assert app.test_client().get(URL + "/cooling").status_code == 503


def test_cooling_storage_failure_preserves_original_live_alarm(setup_api, monkeypatch):
    from legacy.xp_acq_agent.elyse_agent.cooling_safety import CoolingSafety
    app, content, _ = setup_api
    content['cooling_safety'] = CoolingSafety().snapshot()
    def broken():
        raise OSError('disk full')
    monkeypatch.setattr('supervision_workspace_api.store', broken)
    response = app.test_client().get(URL + '/cooling')
    assert response.status_code == 200
    assert response.json['cooling_safety'] == content['cooling_safety']
    assert 'disk full' in response.json['archive_error']


def test_missing_cooling_service_and_unknown_source_are_explicit_not_healthy(setup_api):
    app, _, calls = setup_api
    assert app.test_client().get(URL + "/cooling").status_code == 503
    calls.clear()
    app.config["ELYSE_COOLING_SOURCE"] = "other"
    assert app.test_client().get(URL + "/cooling").status_code == 503
    assert calls == []


def test_retired_xp_runtime_does_not_read_any_receiver(setup_api):
    app, _, calls = setup_api
    app.config["ELYSE_COOLING_SOURCE"] = "xp_runtime"
    assert app.test_client().get(URL + "/cooling").status_code == 503
    assert calls == []


@pytest.mark.parametrize("alias", ["unified", "labview", "xp_control"])
@pytest.mark.parametrize(("source", "label"), [
    ("copied_labview_telemetry", "labview"),
    ("python_daqmx_acquisition", "xp_control"),
    ("federated_orchestrators", "federated_orchestrators"),
])
def test_cooling_alias_preserves_selected_receiver_provenance(setup_api, alias, source, label):
    from legacy.xp_acq_agent.elyse_agent.cooling_safety import CoolingSafety
    app, content, calls = setup_api
    app.config["ELYSE_COOLING_SOURCE"] = alias
    content.update(source=source, cooling_safety=CoolingSafety().snapshot())
    response = app.test_client().get(URL + "/cooling")
    assert response.status_code == 200
    assert response.json["source"] == label
    assert [call for call in calls if call[0] == "proxy"] == [("proxy", api.DEVICE)]


def test_stale_cooling_preserves_latched_incident_and_unmigrated_bank(setup_api):
    from legacy.xp_acq_agent.elyse_agent.cooling_safety import CoolingSafety
    app, content, _ = setup_api
    safety = CoolingSafety().snapshot()
    incident = {"circuit": "CANON", "started_utc": "2026-12-11T12:00:00+00:00",
                "deadline_utc": "2026-12-11T12:02:00+00:00", "remaining_seconds": 0,
                "causes": [{"bank": "C3_IN_DIO96", "index": 0, "signal": "220V", "raw": True}]}
    safety.update(quality="FRESH", active=True, circuits=[incident], stop_state="UNAVAILABLE",
                  journal_error="fixture source journal unavailable")
    content.update(source="federated_orchestrators", cooling_safety=safety)
    content["publications"]["C3_IN_DIO96"].update(age_seconds=2.0)
    content["publications"]["EPS"].update(data=None, age_seconds=None,
        error=dict(status=True, code=-80001, source="UNMIGRATED"))
    client = app.test_client()
    view = client.get(URL).json
    assert view["quality"] == "STALE" and view["unavailable_banks"] == ["EPS"]
    assert view["source_host"] is None
    assert view["snapshot"]["publications"]["EPS"]["data"] is None
    observed = client.get(URL + "/cooling").json["cooling_safety"]
    assert observed["quality"] == "UNKNOWN" and observed["active"] is True
    assert observed["circuits"] == [incident]
    assert observed["journal_error"] == "fixture source journal unavailable"


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
def test_no_mutation_route(setup_api, method):
    app, _, calls = setup_api
    assert (
        getattr(app.test_client(), method)(URL, json={"command": "Start"}).status_code
        == 405
    )
    assert calls == []


def test_receiver_on_does_not_mean_fresh_values(setup_api):
    app, content, _ = setup_api
    content["publications"][api.BANKS[0]]["age_seconds"] = 2.01
    data = app.test_client().get(URL).json
    assert data["server_state"] == "ON" and data["quality"] == "STALE"
    assert data["stale_banks"] == [api.BANKS[0]]


def test_frozen_tango_snapshot_ages_across_successful_http_reads(setup_api, monkeypatch):
    app, content, _ = setup_api
    now = [100.0]
    monkeypatch.setattr(api, "monotonic", lambda: now[0])
    for bank in content["publications"].values():
        bank.update(session_id="producer-1", age_seconds=0.25)
    client = app.test_client()
    assert client.get(URL).json["quality"] == "FRESH"
    now[0] += 1.75
    expired = client.get(URL).json
    assert expired["quality"] == "STALE"
    assert expired["snapshot"]["publications"][api.BANKS[0]]["age_seconds"] == 2.0
    assert expired["snapshot"]["publications"][api.BANKS[0]]["data"] == [1.5, False]

    # A receiver restart cannot turn the same producer sequence into progress.
    content.update(receiver_session="receiver-2", received_this_process=1)
    assert client.get(URL).json["quality"] == "STALE"
    for bank in content["publications"].values():
        bank.update(session_id="producer-2", sequence=0, age_seconds=0.1)
    assert client.get(URL).json["quality"] == "FRESH"

    for bank in content["publications"].values():
        bank.update(session_id="producer-1", sequence=17)
    assert client.get(URL).json["quality"] == "STALE"


def test_synthetic_xp_queue_signed_ack_sink_tango_http_trace(setup_api, monkeypatch, tmp_path):
    from DeviceServers.control.elyse_acq.telemetry_sink import TelemetrySinkStore
    from legacy.xp_acq_agent.elyse_agent.protocol import encode_message, recv_message
    from legacy.xp_acq_agent.elyse_agent.shared_state import LatestSnapshotOutbox
    from legacy.xp_acq_agent.elyse_agent import telemetry_relay

    app, content, calls = setup_api
    xp, everest, web = [10.], [200.], [4000.]
    monkeypatch.setattr(api, "monotonic", lambda: web[0])
    key = b"software-only-telemetry-fixture-key-0000"
    sink = TelemetrySinkStore(key, clock=lambda: everest[0], permitted_producer_kind="copied_acquisition")
    box = LatestSnapshotOutbox(clock=lambda: xp[0])
    archived = []
    monkeypatch.setattr("sqlite3.connect", lambda *a, **k: archived.append((a, k)) or pytest.fail("RAM sample archive"))

    class RelayTransport:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def settimeout(self, _):
            pass

        def sendall(self, message):
            xp[0] += .125
            accepted = sink.accept(recv_message(SimpleNamespace(recv=BytesIO(message).read), 1048576))
            self.reply = BytesIO(encode_message(accepted))

        def recv(self, count):
            return self.reply.read(count)

    def connect(address, timeout):
        assert address == ("127.0.0.1", 18767)
        return RelayTransport()

    monkeypatch.setattr(telemetry_relay.socket, "create_connection", connect)
    relay = telemetry_relay.TelemetryRelay(box, ("127.0.0.1", 18767), key, clock=lambda: xp[0])

    def send(sequence, source_clock, session="copied-boot-a"):
        packet = dict(session_id=session, publication="ACQ_SHARED_STATE", sequence=sequence,
                      source_seconds_1904=source_clock, producer_kind="copied_acquisition", source_site="fixture",
                      error=dict(status=False, code=0, source=""),
                      data=dict(snapshot_version=1, capture_kind="sequential_local_controls",
                                timestamp_origin="xp_receipt_not_card_sample", banks=[
                                    dict(publication=name, data=[1.5, False], lv_type=dict(type="LvVariant"),
                                         error=dict(status=False, code=0, source="")) for name in api.BANKS]))
        box.enqueue(json.dumps(packet), "2026-12-11T12:00:00Z")
        xp[0] += .25
        assert relay.send_once()
        content.clear()
        content.update(sink.snapshot())
        return app.test_client().get(URL).json

    first = send(18, 3_900_000_000.)
    ack = relay.status()["last_ack"]
    trace = first["snapshot"]["last_receipt"]
    assert first["quality"] == "FRESH" and first["source"] == "copied_labview_telemetry"
    assert ack["producer_session"] == trace["producer_session"] == "copied-boot-a"
    assert ack["producer_sequence"] == trace["producer_sequence"] == 18
    assert ack["relay_id"] == trace["relay_id"] == box.relay_id
    assert ack["message_id"] == trace["message_id"] == 1
    assert trace["receiver_session"] == first["snapshot"]["receiver_session"] == sink.receiver_session
    assert trace["age_seconds_on_xp"] == .25 and ack["round_trip_seconds"] == .125
    assert first["tango_read_seconds"] == 0.
    assert trace["received_utc_on_xp"] == "2026-12-11T12:00:00Z"
    assert box.status()["pending"] == 0

    # The source UTC moves both ways while the producer sequence advances.
    for sequence, source_clock in [(19, 3_900_003_600.), (20, 3_899_996_400.)]:
        observed = send(sequence, source_clock)
        assert observed["quality"] == "FRESH"
        assert observed["snapshot"]["last_receipt"]["source_seconds_1904"] == source_clock
    everest[0] += 1.75
    web[0] += 1.75
    content.update(sink.snapshot())
    expired = app.test_client().get(URL).json
    assert expired["quality"] == "STALE" and len(expired["stale_banks"]) == 27
    assert expired["snapshot"]["last_receipt"]["everest_residence_seconds"] == 1.75
    assert expired["snapshot"]["publications"]["C3_IN_DIO96"]["age_seconds"] == 2.
    assert not archived and not list(tmp_path.iterdir())
    assert all(call == ("proxy", api.DEVICE) for call in calls if call[0] == "proxy")
    sink.close()


def test_empty_receiver_reset_does_not_reuse_values(setup_api):
    app, content, _ = setup_api
    client = app.test_client()
    assert client.get(URL).json["quality"] == "FRESH"
    content.update(
        receiver_session="receiver-2", received_this_process=0, publications={}
    )
    data = client.get(URL).json
    assert data["quality"] == "WAITING"
    assert data["snapshot"]["publications"] == {}
    assert len(data["missing_banks"]) == 27


def test_incomplete_and_failed_read_are_not_fresh(setup_api):
    app, content, _ = setup_api
    content["publications"].pop(api.BANKS[-1])
    assert app.test_client().get(URL).json["quality"] == "INCOMPLETE"
    content["publications"][api.BANKS[0]]["error"] = dict(
        status=True, code=42, source="control missing"
    )
    data = app.test_client().get(URL).json
    assert data["quality"] == "READ_ERROR"
    assert data["error_banks"] == [api.BANKS[0]]


def test_nonfinite_and_large_integer_preserved_without_rounding(setup_api):
    app, content, _ = setup_api
    content["publications"][api.BANKS[0]]["data"] = [
        False,
        0,
        {"nonfinite": "NaN"},
        2**63 - 1,
    ]
    value = (
        app.test_client()
        .get(URL)
        .json["snapshot"]["publications"][api.BANKS[0]]["data"]
    )
    assert value == [
        False,
        0,
        {"nonfinite": "NaN"},
        {"integer_decimal": "9223372036854775807"},
    ]


@pytest.mark.parametrize("defect", ["age", "unknown_bank", "hardware", "nan", "mixed_source"])
def test_corrupt_receiver_rejected(setup_api, defect):
    app, content, _ = setup_api
    bank = content["publications"][api.BANKS[0]]
    if defect == "age":
        bank["age_seconds"] = -1
    elif defect == "unknown_bank":
        content["publications"]["UNEXPECTED"] = deepcopy(bank)
    elif defect == "hardware":
        content["hardware_writes"] = True
    elif defect == "mixed_source":
        bank["producer_kind"] = "python_acquisition"
    else:
        bank["data"] = [float("nan")]
    response = app.test_client().get(URL)
    assert response.status_code == 503
    assert response.json["quality"] == "UNAVAILABLE"
    assert "snapshot" not in response.json


def test_offline_returns_503_no_fallback(setup_api, monkeypatch):
    app, _, calls = setup_api

    def fail(_):
        raise RuntimeError("offline")

    monkeypatch.setattr(api.tango_gateway, "create_device_proxy", fail)
    response = app.test_client().get(URL)
    assert response.status_code == 503
    assert calls == []


def test_production_read_requires_existing_jwt_before_tango_access(
    setup_api, monkeypatch
):
    app, _, calls = setup_api
    monkeypatch.setenv("PYCONLYSE_PRODUCTION", "true")
    client = app.test_client()
    assert client.get(URL).status_code == 401
    assert calls == []
    with app.app_context():
        token = create_access_token(identity="operator")
    assert (
        client.get(URL, headers={"Authorization": "Bearer " + token}).status_code == 200
    )
