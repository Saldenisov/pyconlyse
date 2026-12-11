"""Main-web camera bridge reads only fake fixed Tango attributes."""
import base64
from contextlib import contextmanager, nullcontext
import json
import socket
import struct
import threading
from types import SimpleNamespace

import pytest

from tests.web.test_acq_telemetry_api import setup_api, api, URL
from acq_camera_broker import CameraFeedShutdownError, CameraFrameBroker, unavailable


def camera_value(sequence=1, capture='a' * 32):
    metadata = dict(source='python_supervision_ni1409', sequence=sequence, channel=2, capture_session_id=capture,
        width=4, height=4, observed_utc='2026-12-11T12:00:00+00:00', pixel_type='U8', encoding='base64_raw_row_major',
        processing='raw_grab_before_legacy_interlace_bcg_profiles', hardware_acknowledged=False)
    frame = dict(metadata, data=base64.b64encode(bytes(16)).decode(), simulated=False,
                 sample_elapsed_seconds=.01, source_age_seconds=0.,
                 sequence_interpretation='software grab observation, not hardware frame counter')
    return dict(metadata, owner='supervision', available=True, stale=False, age_seconds=0., frame=frame,
                session_id='b' * 32, source_mode='PYTHON_NATIVE', schema_version=1)


def test_broker_worker_start_failure_can_be_retried(monkeypatch):
    broker = CameraFrameBroker(None, None)
    original = threading.Thread.start

    def reject(_):
        raise RuntimeError('synthetic thread start failure')

    monkeypatch.setattr(threading.Thread, 'start', reject)
    try:
        with pytest.raises(RuntimeError, match='synthetic thread start failure'):
            broker.start()
        monkeypatch.setattr(threading.Thread, 'start', original)
        broker.start()
        assert broker.thread is not None and broker.thread.is_alive()
    finally:
        if broker.thread is not None and broker.thread.is_alive():
            assert broker.close()


def test_broker_polls_until_push_appears_and_transfers_once():
    attempts, reads = [], []
    poll_seen, attached = threading.Event(), threading.Event()

    def read_frame(channel):
        reads.append(channel)
        poll_seen.set()
        return camera_value()

    @contextmanager
    def push(receive, **_):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError('synthetic feed not listening')
        assert poll_seen.is_set()
        receive(lambda: camera_value(2))
        attached.set()
        yield

    broker = CameraFrameBroker(read_frame, lambda: {}, monitor_all=True, frame_events=push)
    try:
        broker.start()
        assert poll_seen.wait(2)
        assert attached.wait(2)
        with broker.condition:
            assert broker.condition.wait_for(lambda: broker.changed_frames >= 2, timeout=2)
        assert broker.snapshot(2)['frame']['sequence'] == 2
        assert broker.source_mode == 'local_tcp_push'
        stats = broker.statistics()
        assert (stats['push_attempts'], stats['push_failures'], stats['push_attachments']) == (2, 1, 1)
        assert stats['changed_frames'] == 2  # The selected alias does not count twice.
    finally:
        assert broker.close()


def test_feed_recovers_from_a_partial_record_and_closes_during_blocked_read(monkeypatch):
    pairs = [socket.socketpair(), socket.socketpair()]
    first, second = [pair[0] for pair in pairs]
    next_connection = iter(pair[1] for pair in pairs)
    magic = b'ELYSE_CAMERA_FEED_1\n'
    first.sendall(magic + struct.pack('!I', 20) + b'{')
    first.shutdown(socket.SHUT_WR)
    payload = json.dumps(camera_value(2)).encode()
    second.sendall(magic + struct.pack('!I', len(payload)) + payload)
    received, received_event, status = [], threading.Event(), []

    def connect(address, timeout):
        assert address == ('127.0.0.1', 19701)
        return next(next_connection)

    def frame(read):
        received.append(read())
        received_event.set()

    monkeypatch.setattr(api, 'read_camera_channels', lambda: {'local_frame_stream_port': 19701})
    monkeypatch.setattr(api.socket, 'create_connection', connect)
    try:
        with api.subscribe_camera_frames(frame, report=status.append):
            assert received_event.wait(2)
            assert [value['sequence'] for value in received] == [2]
        assert status == ['connections', 'partial_records', 'disconnects', 'connections', 'records_received']
        assert all(pair[1].fileno() == -1 for pair in pairs)
    finally:
        for pair in pairs:
            for connection in pair:
                connection.close()


def test_close_during_attachment_is_bounded_and_prevents_replacement():
    entered, finish = threading.Event(), threading.Event()

    @contextmanager
    def blocked_attach(receive, *, stop, report):
        entered.set()
        assert finish.wait(3)
        assert stop.is_set()
        yield

    broker = CameraFrameBroker(None, None, frame_events=blocked_attach)
    try:
        broker.start()
        assert entered.wait(2)
        worker = broker.thread
        assert broker.close(timeout=.02) is False
        assert broker.statistics()['lifecycle'] == 'stopping'
        assert broker.start() is False and broker.thread is worker
    finally:
        finish.set()
        assert broker.close()
    assert broker.close()
    assert broker.statistics()['lifecycle'] == 'closed'


def test_close_reports_a_feed_worker_that_has_not_joined():
    release = threading.Event()
    reader = threading.Thread(target=release.wait, daemon=True)
    reader.start()

    @contextmanager
    def push(*_args, **_kwargs):
        yield
        raise CameraFeedShutdownError(reader)

    broker = CameraFrameBroker(None, None, frame_events=push)
    try:
        broker.start()
        with broker.condition:
            assert broker.condition.wait_for(lambda: broker.push_attachments == 1, timeout=1)
        assert broker.close(.05) is False
        assert broker.statistics()['lifecycle'] == 'stopping'
    finally:
        release.set()
        assert broker.close()


def test_event_queue_drops_oldest_under_pressure():
    read_started, release = threading.Event(), threading.Event()

    def read_first():
        read_started.set()
        assert release.wait(2)
        return camera_value(1)

    @contextmanager
    def push(receive, **_):
        receive(read_first)
        yield

    broker = CameraFrameBroker(None, lambda: {}, frame_events=push)
    try:
        broker.start()
        assert read_started.wait(2)
        for sequence in range(2, 22):
            broker._queue_event(lambda sequence=sequence: camera_value(sequence))
        assert broker.statistics()['event_queue_depth'] == 8
        release.set()
        with broker.condition:
            assert broker.condition.wait_for(lambda: broker.changed_frames == 9, timeout=2)
        assert broker.snapshot(2)['frame']['sequence'] == 21
        assert broker.statistics()['event_drops'] == 12
        assert broker.statistics()['published_sequence_gaps'] == 12
    finally:
        release.set()
        assert broker.close()


def test_duplicate_age_survives_outage_and_retired_capture_is_rejected(monkeypatch):
    now = [0.]
    broker = CameraFrameBroker(None, None, clock=lambda: now[0])
    monkeypatch.setattr(broker, 'start', lambda: None)
    broker.publish(2, camera_value(1), alias=True)
    now[0] += 1.
    broker.publish(2, unavailable(), alias=True)
    now[0] += 1.
    broker.publish(2, camera_value(1), alias=True)
    assert broker.snapshot(2)['frame'] is None
    broker.publish(2, camera_value(1, 'c' * 32), alias=True)
    broker.publish(2, camera_value(2), alias=True)
    assert broker.snapshot()['frame']['capture_session_id'] == 'c' * 32
    stats = broker.statistics()
    assert stats['changed_frames'] == 2 and stats['duplicate_frames'] == 1 and stats['replayed_frames'] == 1


def test_slow_stream_skips_to_latest_and_uses_keepalive_for_duplicate(monkeypatch):
    broker = CameraFrameBroker(None, None)
    monkeypatch.setattr(broker, 'start', lambda: None)
    broker.publish(2, camera_value(1))
    with broker.subscribe(2):
        stream = broker.events(2, reserved=True)
        try:
            assert json.loads(next(stream).splitlines()[1][6:])['sequence'] == 1
            for sequence in range(2, 13):
                broker.publish(2, camera_value(sequence))
            assert json.loads(next(stream).splitlines()[1][6:])['sequence'] == 12
            assert broker.statistics()['sse_skipped'] == 10
            broker.publish(2, camera_value(12))
            assert next(stream) == b': keepalive\n\n'
            assert broker.statistics()['sse_frames'] == 2
        finally:
            stream.close()


def test_camera_assembly_reuses_broker_after_writer_start_failure(setup_api, monkeypatch):
    import supervision_camera_setup as setup

    app, _, _ = setup_api
    monkeypatch.setattr(setup, 'atexit', SimpleNamespace(register=lambda _: None))
    monkeypatch.setattr(setup, 'create_observer_proxy', object)
    monkeypatch.setattr(setup, 'read_camera_channels', lambda **_: {})
    monkeypatch.setattr(setup, 'read_camera_source', lambda *_args, **_kwargs: unavailable())
    monkeypatch.setattr(setup, 'subscribe_camera_frames', lambda *_args, **_kwargs: nullcontext())
    monkeypatch.delenv('ELYSE_TELEMETRY_ARCHIVE_CONFIG', raising=False)
    start = threading.Thread.start
    refused = []

    def refuse_once(thread):
        if thread.name == 'supervision-centroid-postgres' and not refused:
            refused.append(thread)
            raise RuntimeError('writer thread unavailable')
        return start(thread)

    monkeypatch.setattr(threading.Thread, 'start', refuse_once)
    broker, diagnostics = setup.configure_supervision_camera(app)
    try:
        app.extensions['start_supervision_monitor']()
        first = broker.thread
        assert first.is_alive() and diagnostics.threads is None
        assert diagnostics.archive['state'] == 'DEGRADED'
        app.extensions['start_supervision_monitor']()
        assert broker.thread is first and len(diagnostics.threads) == 1
    finally:
        assert app.extensions['close_supervision_monitor']()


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
