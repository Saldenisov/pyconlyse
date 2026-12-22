import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask
from tests._tango_stub import install_tango_stub


class CollectionPatch:
    def setitem(self, mapping, key, value):
        mapping[key] = value


install_tango_stub(CollectionPatch())
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import pump_probe_vd2_api as vd2
from vd2_alignment_presets import AlignmentSnapshots, CHANNELS, DEVICE


def channels():
    return [dict(id=slot, name=name, value=1, measured=1, min=-15, max=15, state=1)
            for slot, name in zip([1, 3, 5, 6, 7, 9, 11, 12], CHANNELS)]


def payload(**extra):
    return dict(device=DEVICE, kind="manual_best", expected=channels(), operation_id=str(uuid.uuid4()), **extra)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(vd2, "_alignment_snapshots", lambda: AlignmentSnapshots(tmp_path / "db"))
    monkeypatch.setattr(vd2, "_alignment_current_snapshot", channels)
    monkeypatch.setattr(vd2, "_lifecycle", lambda: pytest.fail("preset access must not construct/recover lifecycle"))
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(vd2.pump_probe_vd2_api)
    return app.test_client()


def test_list_is_database_only_and_saved_currents_survive_next_request(client, monkeypatch):
    monkeypatch.setattr(vd2, "DeviceProxy", lambda *args: pytest.fail("listing must not reach hardware"))
    assert client.get("/api/pump-probe-vd2/alignment/snapshots").json["recommended"] is None
    saved = client.post("/api/pump-probe-vd2/alignment/snapshots", json=payload())
    assert saved.status_code == 201
    data = client.get("/api/pump-probe-vd2/alignment/snapshots").json
    assert data["best"] == saved.json["snapshot"]
    assert data["best"]["channels"][1]["id"] == 3


@pytest.fixture
def elyse_banks(monkeypatch):
    import vd2_elyse_presets as elyse

    def publication(name, size):
        return {"stale": False, "error": {"status": False, "code": 0}, "data": [0.0] * size,
                "lv_type": {"type": "Cluster", "name": name, "fields": [{"type": "DBL"} for _ in range(size)]}}

    banks = {name: publication(name, 10) for name in ("C6NI6703", "C7NI6703", "C8NI6703")}
    banks["C1NI6071E"] = publication("C1NI6071E", 64)
    banks["C1NI6071E"]["data"][45] = 66.06
    banks["C8NI6703"]["data"][5] = 160.0
    c7 = banks["C7NI6703"]["data"]
    c6 = banks["C6NI6703"]["data"]
    c7[5] = 50.0
    c7[6], c7[7], c7[3], c7[4], c6[7] = 1.23, -2.34, 3.45, 4.56, -0.07
    monkeypatch.setattr(elyse, "read_live_snapshot", lambda: (None, "ON"))
    monkeypatch.setattr(elyse, "present_snapshot", lambda *_: {
        "server_state": "ON",
        "snapshot": {"publications": banks},
    })
    return banks


def test_saves_elyse_setpoints_in_the_same_archive_point(client, elyse_banks):
    endpoint = "/api/pump-probe-vd2/alignment/snapshots"
    saved = client.post(endpoint, json=payload(include_elyse=True))
    assert saved.status_code == 201
    points = saved.json["snapshot"]["elyse"]
    assert [(p["id"], p["value"]) for p in points] == [(0, 1.23), (1, -2.34), (2, 3.45), (3, 4.56), (5, -0.07)]
    snapshot = saved.json["snapshot"]
    bank = {(c["line"], c["id"]): c for c in snapshot["elyse_channels"]}
    assert len(bank) == len(snapshot["elyse_channels"]) == 20
    assert bank["direct", 2] == {
        "name": "Phase HF / Laser", "id": 2, "line": "direct", "uid": "20222", "unit": "°",
        "consigne": {"value": 160.0, "quality": "FRESH"}, "lecture": {"value": 66.06, "quality": "FRESH"},
    }
    assert bank["direct", 1]["consigne"] == {"value": 50.0, "quality": "FRESH"}
    assert bank["direct", 1]["lecture"] == {"value": 0.0, "quality": "FRESH"}
    assert bank["deviated", 2]["consigne"] == {"value": 3.45, "quality": "FRESH"}
    assert snapshot["elyse_shared"] is True
    assert len(snapshot["channels"]) == 8 and all(c["measured"] == 1 for c in snapshot["channels"])
    archive = client.get(endpoint, query_string={"archive": "1"}).json
    history = client.get(endpoint).json
    assert history["elyse_snapshot_version"] == archive["elyse_snapshot_version"] == 2
    for data in (archive["presets"][0], history["best"], history["recommended"]):
        assert data["elyse"] == points
        assert data["elyse_shared"] is True
        assert data["elyse_channels"] == snapshot["elyse_channels"]
    elyse_banks.clear()
    rejected = client.post(endpoint, json=payload(include_elyse=True))
    assert rejected.status_code == 409
    assert "stale" in rejected.json["error"]
    assert client.get(endpoint).json["history"] == [saved.json["snapshot"]]


def test_phase_stale_rejects_new_saves_and_full_restore_baseline_only(client, elyse_banks):
    endpoint = "/api/pump-probe-vd2/alignment/snapshots"
    def save(kind="manual_best", **extra):
        return client.post(endpoint, json={**payload(include_elyse=True), "kind": kind, **extra})

    original = save().json["snapshot"]
    baseline = save("before_restore", parent_id=original["id"]).json["snapshot"]
    assert baseline["elyse_shared"] is True
    elyse_banks["C8NI6703"]["stale"] = True
    for response in (save(), save("before_restore", parent_id=baseline["id"])):
        assert response.status_code == 409
        assert "Phase HF / Laser" in response.json["error"]
    zero = save("before_zero").json["snapshot"]
    assert zero["elyse_shared"] is False
    assert zero["elyse_focale_only"] is True
    assert zero["elyse_channels"][2]["consigne"] == {"value": None, "quality": "STALE"}
    legacy = client.post(endpoint, json=payload()).json["snapshot"]
    assert "elyse_channels" not in legacy
    for source in (legacy, zero):
        previous = save("before_restore", parent_id=source["id"]).json["snapshot"]
        assert previous["elyse_shared"] is False
        assert previous.get("elyse_focale_only", False) == (source == zero)
        assert save("before_restore", parent_id=previous["id"]).json["snapshot"]["elyse_shared"] is False


def test_bad_focale_is_rejected_but_missing_readbacks_are_never_saved_as_zero(client, elyse_banks):
    endpoint = "/api/pump-probe-vd2/alignment/snapshots"
    elyse_banks["C7NI6703"]["data"][5] = False
    rejected = client.post(endpoint, json=payload(include_elyse=True))
    assert rejected.status_code == 409 and "Focale" in rejected.json["error"]
    elyse_banks["C7NI6703"]["data"][5] = 0.0
    elyse_banks["C8NI6703"]["data"][5] = 0.0
    del elyse_banks["C1NI6071E"]
    result = client.post(endpoint, json=payload(include_elyse=True)).json["snapshot"]
    for c in result["elyse_channels"][1:3]:
        assert c["consigne"] == {"value": 0.0, "quality": "FRESH"}
        assert c["lecture"] == {"value": None, "quality": "MISSING"}


def test_archive_pages_saved_points_without_return_snapshots(client, monkeypatch):
    monkeypatch.setattr("vd2_alignment_presets.ARCHIVE_PAGE_SIZE", 2)
    endpoint = "/api/pump-probe-vd2/alignment/snapshots"
    saved = [client.post(endpoint, json=payload()).json["snapshot"] for _ in range(3)]
    rollback = payload()
    rollback["kind"] = "before_search"
    assert client.post(endpoint, json=rollback).status_code == 201
    monkeypatch.setattr(vd2, "_alignment_current_snapshot", lambda: pytest.fail("Archive is read-only"))
    page = client.get(endpoint, query_string={"archive": "1"}).json
    assert [preset["id"] for preset in page["presets"]] == [saved[2]["id"], saved[1]["id"]]
    older = client.get(endpoint, query_string={"archive": "1", "before": page["next_before"]}).json
    assert [preset["id"] for preset in older["presets"]] == [saved[0]["id"]]
    assert older["next_before"] is None
    assert client.get(endpoint, query_string={"archive": "1", "before": "0"}).status_code == 400


def test_idempotent_retry_does_not_read_hardware_again(client, monkeypatch):
    request = payload()
    first = client.post("/api/pump-probe-vd2/alignment/snapshots", json=request)
    monkeypatch.setattr(vd2, "_alignment_current_snapshot", lambda: pytest.fail("replay reread hardware"))
    repeated = client.post("/api/pump-probe-vd2/alignment/snapshots", json=request)
    assert repeated.status_code == 200
    assert repeated.json == first.json
    request["context"] = {"different": True}
    assert client.post("/api/pump-probe-vd2/alignment/snapshots", json=request).status_code == 409


def test_db_failure_or_missing_parent_precedes_native_reads(client, monkeypatch, tmp_path):
    monkeypatch.setattr(vd2, "_alignment_current_snapshot", lambda: pytest.fail("must persist before native access"))
    request = payload()
    request.update(kind="before_restore", parent_id="not-found")
    assert client.post("/api/pump-probe-vd2/alignment/snapshots", json=request).status_code == 409
    monkeypatch.setattr(vd2, "_alignment_snapshots", lambda: AlignmentSnapshots(tmp_path))
    assert client.post("/api/pump-probe-vd2/alignment/snapshots", json=payload()).status_code == 503


@pytest.mark.parametrize("data", ["null", "{}", '{"device":"x","device":"y"}', '{"value":NaN}'])
def test_malformed_requests_never_reach_native(client, monkeypatch, data):
    monkeypatch.setattr(vd2, "_alignment_current_snapshot", lambda: pytest.fail("invalid request reached native"))
    assert client.post("/api/pump-probe-vd2/alignment/snapshots", data=data, content_type="application/json").status_code == 400


def test_changed_readback_or_off_output_does_not_create_best(client, monkeypatch):
    values = channels()
    values[-1]["state"] = 0
    monkeypatch.setattr(vd2, "_alignment_current_snapshot", lambda: values)
    assert client.post("/api/pump-probe-vd2/alignment/snapshots", json=payload()).status_code == 409
    values[-1]["state"] = 1
    values[-1]["value"] = 2
    values[-1]["measured"] = 2
    assert client.post("/api/pump-probe-vd2/alignment/snapshots", json=payload()).status_code == 409
    assert client.get("/api/pump-probe-vd2/alignment/snapshots").json["history"] == []


@pytest.mark.parametrize("callable_failed", [False, True])
def test_native_reader_only_reads_fixed_attributes_and_handles_pytango_failure_property(monkeypatch, callable_failed):
    values = channels()
    data = dict(names=list(CHANNELS), ids=[c["id"] for c in values], states=[1]*8,
                currents_setpoint=[1]*8, currents_meas=[1]*8, current_limits=[-15, 15]*8)
    class Proxy:
        def set_timeout_millis(self, value):
            assert value == 5000
        def read_attributes(self, names):
            assert set(names) == set(data)
            return [SimpleNamespace(value=data[name], has_failed=(lambda: False) if callable_failed else False) for name in names]
        def command_inout(self, *args):
            pytest.fail("snapshot reader issued a hardware command")
    def proxy(device):
        assert device == DEVICE
        return Proxy()
    monkeypatch.setattr(vd2, "DeviceProxy", proxy)
    assert vd2._alignment_current_snapshot() == values


def test_auth_failure_precedes_db_and_native(client, monkeypatch):
    import mutation_auth
    from flask_jwt_extended.exceptions import JWTExtendedException
    monkeypatch.setattr(mutation_auth, "mutation_auth_required", lambda: True)
    def deny():
        raise JWTExtendedException("No login")
    monkeypatch.setattr(mutation_auth, "verify_jwt_in_request", deny)
    monkeypatch.setattr(vd2, "_alignment_snapshots", lambda: pytest.fail("unauthenticated DB access"))
    assert client.post("/api/pump-probe-vd2/alignment/snapshots", json=payload()).status_code == 401
