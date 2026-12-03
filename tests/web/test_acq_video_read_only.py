"""Main-web camera bridge reads only fake fixed Tango attributes."""
import base64
import json
from types import SimpleNamespace

import pytest

from tests.web.test_acq_telemetry_api import setup_api, api, URL
from acq_camera_broker import CameraFrameBroker


@pytest.fixture
def observer(setup_api, monkeypatch):
    app, unused_snapshot, calls = setup_api
    payload = dict(owner="supervision", available=False, stale=True, frame=None)
    class Proxy:
        def set_timeout_millis(self, timeout):
            calls.append(("timeout", timeout))
        def read_attribute(self, name):
            calls.append(("read_attribute", name))
            return SimpleNamespace(has_failed=False, value=json.dumps(payload))
    def factory(name):
        calls.append(("proxy", name))
        return Proxy()
    monkeypatch.setattr(api.tango_gateway, "create_device_proxy", factory)
    return app.test_client(), payload, calls


def test_video_reads_only_existing_ds_attribute_without_commands_or_xp_access(observer):
    client, payload, calls = observer
    result = client.get(URL + "/video")
    assert result.status_code == 200 and result.json["frame"] is None
    assert result.json["owner"] == "supervision" and result.json["schema_version"] == 1
    assert calls == [("proxy", api.DEVICE), ("timeout", 1500), ("read_attribute", "video_json")]
    assert result.headers["Cache-Control"] == "no-store"


def test_orchestrators_metadata_is_read_only_and_lease_tokens_are_not_exposed(observer):
    client, payload, calls = observer
    payload.clear()
    payload.update(federated=False, migration_mode="acquisition_legacy_supervision_read_only",
        owners=dict(supervision=dict(runtime=dict(control=dict(lease="must-not-expose")))))
    result = client.get(URL + "/owners")
    assert result.status_code == 200 and result.json["federated"] is False
    assert "lease" not in result.text
    assert calls[-1] == ("read_attribute", "orchestrators_json")


@pytest.mark.parametrize("change", [dict(owner="acquisition"), dict(available="true")])
def test_unexpected_video_contract_fails_closed(observer, change):
    client, payload, calls = observer
    payload.update(change)
    result = client.get(URL + "/video")
    assert result.status_code == 503 and result.json["frame"] is None


def test_half_resolution_preview_keeps_raw_snapshot_and_coordinates(setup_api, monkeypatch):
    app, _, _ = setup_api
    raw = base64.b64encode(bytes([10, 10, 30, 30, 10, 10, 30, 30,
                                 90, 90, 240, 240, 90, 90, 240, 240])).decode('ascii')
    frame = dict(width=4, height=4, channel=2, sequence=1, data=raw)
    diagnostics = dict(width=4, height=4, current=dict(x=3.5, y=3.5))
    broker = CameraFrameBroker(None, None)
    monkeypatch.setattr(broker, 'start', lambda: None)
    broker.publish(2, dict(available=True, age_seconds=0., frame=frame, diagnostics=diagnostics))
    monkeypatch.setitem(app.extensions, 'supervision_camera_broker', broker)
    client = app.test_client()

    preview = client.get(URL + '/video?channel=2&scale=2').json
    assert preview['diagnostics']['width'] == 4
    assert preview['diagnostics']['current']['x'] == 3.5
    assert (preview['frame']['width'], preview['frame']['height']) == (4, 4)
    assert 'data' not in preview['frame']
    reduced = preview['frame']['preview']
    assert (reduced['width'], reduced['height']) == (2, 2)
    assert base64.b64decode(reduced['data']) == bytes([10, 30, 90, 240])

    with client.get(URL + '/video/stream?channel=2&scale=2', buffered=False) as response:
        event, data = next(iter(response.response)).splitlines()[:2]
        assert event == b'event: frame'
        assert json.loads(data.removeprefix(b'data: '))['frame']['preview'] == reduced
    assert client.get(URL + '/video?channel=2').json['frame'] == frame
    assert client.get(URL + '/video/stream?scale=3').status_code == 400
