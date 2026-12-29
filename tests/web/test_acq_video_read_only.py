"""Main-web camera bridge reads only fake fixed Tango attributes."""
import base64
from contextlib import nullcontext
import gc
import hashlib
import json
import struct
from types import SimpleNamespace
import weakref
import zlib

import pytest

from tests.web.test_acq_telemetry_api import api, URL, setup_api as setup_api
import acq_camera_broker
from acq_camera_broker import CameraFrameBroker, gzip_events
from supervision_diagnostics import analyse_u8, decode_frame


@pytest.fixture
def observer(request, monkeypatch):
    app, unused_snapshot, calls = request.getfixturevalue("setup_api")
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


def test_half_resolution_preview_keeps_raw_snapshot_and_coordinates(request, monkeypatch):
    app, _, _ = request.getfixturevalue("setup_api")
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


def test_supervision_u8_preserves_fractional_threshold_profiles_and_fingerprint():
    raw = bytes([0, 0, 0, 0,
                 0, 8, 9, 1,
                 0, 10, 0, 1,
                 1, 1, 1, 1])
    frame = dict(width=4, height=4, channel=2, sequence=1, data=base64.b64encode(raw).decode(),
                 encoding='base64_raw_row_major', pixel_type='U8', simulated=False,
                 source='python_supervision_ni1409', processing='raw', capture_session_id='b' * 32,
                 observed_utc='2026-01-01T00:00:00+00:00')
    decoded = decode_frame('ni1409:2', dict(owner='supervision', session_id='a' * 32, frame=frame,
                                           age_seconds=0., available=True, stale=False))
    prefix = json.dumps([4, 4, frame['source'], 'raw', frame['observed_utc']], separators=(',', ':'))
    assert decoded['fingerprint'] == hashlib.sha256(prefix.encode() + raw).hexdigest()
    metrics = analyse_u8(decoded['raw'], 4, 4)
    assert metrics['valid'] and metrics['peak'] == 10
    assert (metrics['background'], metrics['threshold']) == (.5, 3.5)
    assert (metrics['total_intensity'], metrics['foreground_fraction']) == (16.5, 3 / 16)
    assert metrics['profiles'] == dict(x=[0., 11., 5.5, 0.], y=[0., 10., 6.5, 0.])
    assert (metrics['x'], metrics['y']) == (22 / 16.5, 23 / 16.5)
    assert not analyse_u8(bytes([255]) * 16, 4, 4)['valid']


class _Pixels(str):
    # Like plain immutable strings, deep copies share the pixel storage.
    def __deepcopy__(self, memo):
        return self


@pytest.mark.parametrize('compressed', [False, True])
def test_suspended_stream_releases_replaced_frame_and_resumes_with_latest(monkeypatch, compressed):
    broker = CameraFrameBroker(None, None)
    monkeypatch.setattr(broker, 'start', lambda: None)
    pixels = _Pixels('AQIDBA==')
    ref = weakref.ref(pixels)
    broker.publish(2, dict(available=True, frame=dict(sequence=1, channel=2, data=pixels)))
    del pixels
    events = broker.events(2)
    if compressed:
        events = gzip_events(events)
        decoder = zlib.decompressobj(31)

    def receive():
        chunk = next(events)
        return decoder.decompress(chunk) if compressed else chunk

    try:
        assert b'AQIDBA==' in receive()
        for sequence in (2, 3):
            broker.publish(2, dict(available=True, frame=dict(sequence=sequence, channel=2, data='BAQEBQ==')))
        gc.collect()
        assert ref() is None
        assert b'"sequence":3' in receive()
    finally:
        events.close()
    assert not broker.subscribers


def test_broker_shutdown_releases_queued_wire_records_and_latest_pixels():
    broker = CameraFrameBroker(None, None)
    pixels, wire = _Pixels('AQIDBA=='), _Pixels('pending record')
    refs = weakref.ref(pixels), weakref.ref(wire)
    broker.publish(2, dict(available=True, frame=dict(sequence=1, channel=2, data=pixels)))
    broker._queue_event(lambda wire=wire: wire)
    del pixels, wire
    assert all(ref() is not None for ref in refs)
    assert broker.close()
    gc.collect()
    assert all(ref() is None for ref in refs)


def test_stalled_camera_shutdown_drops_backlog_and_refuses_late_publication():
    broker = CameraFrameBroker(None, None)
    held = []

    def publish(sequence):
        pixels = _Pixels('AQIDBA==')
        held.append(weakref.ref(pixels))
        broker.publish(2, dict(available=True, frame=dict(
            sequence=sequence, channel=2, data=pixels,
        )))
        broker._queue_event(lambda: pixels)

    publish(1)
    assert held[0]() is not None
    # A worker returning from an in-flight read during join must not
    # repopulate the broker, even when it misses the shutdown deadline.
    broker.thread = SimpleNamespace(
        join=lambda timeout: publish(2), is_alive=lambda: True
    )
    assert broker.close() is False
    publish(3)
    assert not broker.entries and not broker.pending_events
    assert all(ref() is None for ref in held)
    broker.thread = None
    assert broker.close() is True
    assert not broker.snapshot(2, wait=0)['available']
    assert broker.thread is None


def test_close_interrupts_snapshot_wait_without_a_new_frame(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    broker = CameraFrameBroker(None, None)
    waiting = Event()
    wait = broker.condition.wait

    def observed_wait(timeout):
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(broker, 'start', lambda: None)
    monkeypatch.setattr(broker.condition, 'wait', observed_wait)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(broker.snapshot, 2, wait=4)
        assert waiting.wait(2)
        assert broker.close()
        assert not result.result(timeout=1)['available']


def test_observer_json_size_limit_counts_utf8_bytes(monkeypatch):
    monkeypatch.setattr(api, 'MAX_JSON_BYTES', 9)
    assert api._observer_json('{"x":"1"}') == {'x': '1'}
    with pytest.raises(ValueError, match='Bounded observer JSON'):
        api._observer_json('{"x":"\u00e9"}')


@pytest.mark.parametrize('close_during_resize', [False, True])
def test_preview_stream_shutdown_releases_both_pixel_buffers(monkeypatch, close_during_resize):
    resize = acq_camera_broker._half_frame
    reduced = []

    def tracked_resize(width, height, data):
        if close_during_resize:
            assert broker.close()
        w, h, encoded = resize(width, height, data)
        pixels = _Pixels(encoded)
        reduced.append(weakref.ref(pixels))
        return w, h, pixels

    monkeypatch.setattr(acq_camera_broker, '_half_frame', tracked_resize)
    broker = CameraFrameBroker(None, None)
    monkeypatch.setattr(broker, 'start', lambda: None)
    raw = _Pixels('AQIDBA==')
    ref = weakref.ref(raw)
    broker.publish(2, dict(available=True, frame=dict(sequence=1, channel=2, width=2, height=2, data=raw)))
    del raw
    events = broker.events(2, preview=True)
    try:
        assert b'"preview"' in next(events)
    finally:
        events.close()
    assert len(reduced) == 1
    if not close_during_resize:
        assert ref() is not None and reduced[0]() is not None
        assert broker.close()
    gc.collect()
    assert ref() is None and reduced[0]() is None


def test_live_reductions_follow_publications_and_expire_with_pixels(monkeypatch):
    now = [0.]
    resized = []
    half_frame = acq_camera_broker._half_frame

    def resize(width, height, data):
        w, h, encoded = half_frame(width, height, data)
        reduced = _Pixels(encoded)
        resized.append(weakref.ref(reduced))
        return w, h, reduced

    monkeypatch.setattr(acq_camera_broker, '_half_frame', resize)
    broker = CameraFrameBroker(None, None, clock=lambda: now[0])
    monkeypatch.setattr(broker, 'start', lambda: None)
    originals = []
    for sequence in range(10):
        data = _Pixels(base64.b64encode(bytes([sequence] * 4)).decode())
        originals.append(weakref.ref(data))
        broker.publish(2, dict(available=True, age_seconds=0., stale=False,
                               frame=dict(width=2, height=2, sequence=sequence, channel=2, data=data)))
        del data
        for _ in range(3):
            assert broker.preview(broker.snapshot(2))['frame']['preview']['width'] == 1
        assert len(resized) == sequence + 1
        assert all(ref() is None for ref in originals[:-1] + resized[:-1])
        now[0] += .04

    assert originals[-1]() is not None and resized[-1]() is not None
    now[0] += 2
    stale = broker.snapshot(2)
    assert stale['stale'] and not stale['available'] and stale['frame'] is None
    assert originals[-1]() is None and resized[-1]() is None
    assert broker.close()


def test_preview_cache_is_shared_by_one_brokers_views_only(monkeypatch):
    resize = acq_camera_broker._half_frame
    calls = []

    def tracked_resize(width, height, data):
        calls.append((width, height))
        return resize(width, height, data)

    monkeypatch.setattr(acq_camera_broker, '_half_frame', tracked_resize)
    first, second = CameraFrameBroker(None, None), CameraFrameBroker(None, None)
    frame = dict(available=True, frame=dict(width=2, height=2, data='AQIDBA=='))
    expected = first.preview(frame)
    assert first.preview(frame) == second.preview(frame) == expected
    assert len(calls) == 2
    assert first.close()
    assert second.preview(frame) == expected
    assert len(calls) == 2
    assert second.close()


@pytest.mark.parametrize('truncated', [False, True])
def test_camera_feed_drops_failed_record_before_reconnect(monkeypatch, truncated):
    records, released = [], []
    calls = []

    def read(size):
        if size == 4:
            return struct.pack('!I', 8)
        if size == 8:
            raw = _Pixels('1234567' if truncated else '12345678')
            records.append(weakref.ref(raw))
            return raw
        return b'ELYSE_CAMERA_FEED_1\n'

    def receive(reader):
        calls.append(True)
        raise ValueError('Observation rejected')

    def connect(*args, **kwargs):
        if attempts:
            # The pump is still running, between the failed read and its retry.
            stop.set()
            released.append(records[0]() is None)
            raise EOFError
        attempts.append(True)
        return connection

    attempts = []
    connection, frames = nullcontext(), nullcontext()
    connection.makefile = lambda mode: frames
    frames.read = read
    stop = api.Event()
    monkeypatch.setattr(stop, 'wait', lambda timeout: None)
    monkeypatch.setattr(api, 'Event', lambda: stop)
    monkeypatch.setattr(api, 'Thread', lambda *, target, **kw: SimpleNamespace(start=target, join=lambda timeout: None))
    monkeypatch.setattr(api, 'read_camera_channels', lambda: dict(local_frame_stream_port=1234))
    monkeypatch.setattr(api, 'socket', SimpleNamespace(create_connection=connect))
    with api.subscribe_camera_frames(receive):
        assert released == [True]
        assert len(calls) == int(not truncated)
