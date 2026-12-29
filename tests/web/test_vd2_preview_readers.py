"""Simultaneous VD2 detector viewers using in-memory camera and coordinator doubles."""

from concurrent.futures import ThreadPoolExecutor
from gzip import decompress
import json
import struct
from threading import Barrier, Event, Lock
from unittest.mock import call

from tests.web import test_vd2_preview_cache as preview_cache
from web.backend import vd2_preview_wire as wire


rig = preview_cache.rig


def _remote_read(rig, encoding="gzip"):
    return rig.client.application.test_client().get(
        "/vd2/preview", headers={"Accept": wire.PREVIEW_MEDIA_TYPE, "Accept-Encoding": encoding},
        environ_base={"REMOTE_ADDR": "192.0.2.1"},
    )


def _unpack(response):
    assert response.mimetype == wire.PREVIEW_MEDIA_TYPE
    data = decompress(response.data) if response.headers.get("Content-Encoding") == "gzip" else response.data
    offset = 4 + struct.unpack_from("<I", data)[0]
    return json.loads(data[4:offset]), data[offset:]


def test_simultaneous_detector_readers_share_compression(rig, monkeypatch):
    # The first GET owns the preview while encoding. Three overlapping
    # readers take the existing short-lived detector fallback.
    compress, prefer_identity = wire.compress, wire._prefer_identity
    started, all_readers = Event(), Event()
    lock = Lock()
    reads = encodes = 0

    def negotiate(media_type):
        nonlocal reads
        with lock:
            reads += 1
            if reads == 4:
                all_readers.set()
        return prefer_identity(media_type)

    def compress_frame(*args, **kwargs):
        nonlocal encodes
        with lock:
            encodes += 1
        started.set()
        assert all_readers.wait(5)
        return compress(*args, **kwargs)

    monkeypatch.setattr(wire, "_prefer_identity", negotiate)
    monkeypatch.setattr(wire, "compress", compress_frame)
    with ThreadPoolExecutor(max_workers=4) as pool:
        first = pool.submit(_remote_read, rig)
        assert started.wait(5)
        others = [pool.submit(_remote_read, rig) for _ in range(3)]
        responses = [job.result(timeout=5) for job in [first, *others]]
    assert encodes == 1
    assert rig.reader.ReadPreviewFrame.call_count == 1
    assert responses[0].headers["Content-Encoding"] == "gzip"
    assert _unpack(responses[0])[1] == bytes([0, 254])
    assert all(response.data == responses[0].data for response in responses)
    assert _remote_read(rig).data == responses[0].data
    assert rig.reader.ReadPreviewFrame.call_count == 2


def test_slow_fallback_does_not_block_identity_or_replace_newer_frame(rig, monkeypatch):
    first = rig.client.get("/vd2/preview").json
    compress = wire.compress
    started, release = Event(), Event()
    encodes = []

    def compress_frame(data, **kwargs):
        encodes.append(data)
        if len(encodes) == 1:
            started.set()
            assert release.wait(5)
        return compress(data, **kwargs)

    monkeypatch.setattr(wire, "compress", compress_frame)
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            with rig.lock:
                slow = pool.submit(_remote_read, rig)
                assert started.wait(5)
                identity = pool.submit(_remote_read, rig, "identity").result(timeout=3)
                assert "Content-Encoding" not in identity.headers
                assert _unpack(identity)[0]["received_at"] == first["received_at"]
            rig.reader.ReadPreviewFrame.return_value = (
                "vd2-preview-v1", struct.pack("<qqHHHH", 101, 9, 2, 1, 300, 200),
            )
            latest = pool.submit(_remote_read, rig).result(timeout=3)
            assert _unpack(latest)[1] == bytes([254, 0])
        finally:
            release.set()
        assert _unpack(slow.result(timeout=5))[1] == bytes([0, 254])
    assert _remote_read(rig).data == latest.data
    assert len(encodes) == 2
    assert rig.reader.ReadPreviewFrame.call_count == 3


def test_failed_fallback_compression_can_be_retried(rig, monkeypatch):
    first = rig.client.get("/vd2/preview").json
    with rig.lock:
        with monkeypatch.context() as patch:
            def failed(*args, **kwargs):
                raise OSError("compression failed")

            patch.setattr(wire, "compress", failed)
            assert _remote_read(rig).status_code == 503
        assert _unpack(_remote_read(rig))[0]["received_at"] == first["received_at"]
    rig.reader.ReadPreviewFrame.assert_called_once_with()


def test_status_readers_do_not_share_disconnect_phase_or_gain(rig):
    readers = Barrier(4)

    def state(command):
        assert command == "GetState"
        index = readers.wait(timeout=5)
        if index == 0:
            raise ConnectionError("disconnected")
        return json.dumps(dict(rig.state, phase="live" if index == 1 else "waiting_for_trigger",
                               operating_mcp_gain=10 + index, values={"operating_mcp_gain": 0}))

    def read():
        return rig.client.application.test_client().get("/vd2/state")

    rig.coordinator.command_inout.side_effect = state
    with rig.lock, ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(read) for _ in range(4)]
        responses = [job.result(timeout=6) for job in jobs]
    assert [r.json for r in responses if r.status_code == 503] == [{"success": False, "error": "disconnected"}]
    assert sorted((r.json["coordinator"]["phase"], r.json["values"]["operating_mcp_gain"])
                  for r in responses if r.status_code == 200) == [
        ("live", 11), ("waiting_for_trigger", 12), ("waiting_for_trigger", 13),
    ]
    assert rig.coordinator.command_inout.call_args_list == [call("GetState")] * 4
    rig.reader.ReadPreviewFrame.assert_not_called()


def test_gain_change_does_not_wait_for_encoding_or_restore_the_old_frame(rig, monkeypatch):
    """The sensor read still excludes commands. Only the frozen display can outlive a gain change."""
    started, release, adjusted = Event(), Event(), Event()
    rig.api._mutation_payload = lambda _fields: ({"value": 10}, None)
    rig.api._target = lambda *_: {}
    rig.api._approval_or_response = lambda *_: None
    original = wire.compress
    read_locks = []

    def sensor():
        read_locks.append(rig.lock.locked())
        return rig.reader.ReadPreviewFrame.return_value

    def suspend(*args, **kwargs):
        started.set()
        assert release.wait(8)
        return original(*args, **kwargs)

    def command(name, *args):
        if name == "GetState":
            return json.dumps(rig.state)
        assert (name, args) == ("SetOperatingMcpGain", (10,))
        assert rig.lock.locked()
        rig.state["operating_mcp_gain"] = 10
        adjusted.set()
        return 10

    rig.reader.ReadPreviewFrame.side_effect = sensor
    rig.coordinator.command_inout.side_effect = command
    monkeypatch.setattr(wire, "compress", suspend)
    with ThreadPoolExecutor(max_workers=2) as pool:
        read = pool.submit(_remote_read, rig)
        assert started.wait(5)
        try:
            change = pool.submit(rig.client.application.test_client().post,
                                 "/vd2/parameter/mcp_gain", json={"value": 10})
            assert adjusted.wait(3)
            assert change.result(timeout=3).json["value"] == 10
            assert not rig.client.get("/vd2/preview").json["frame_available"]
        finally:
            release.set()
        previous = _unpack(read.result(timeout=5))[0]
    with rig.lock:
        assert not rig.client.get("/vd2/preview").json["frame_available"]
    assert _unpack(_remote_read(rig))[0]["received_at"] != previous["received_at"]
    assert read_locks == [True, True]
    assert rig.coordinator.command_inout.call_args_list.count(call("SetOperatingMcpGain", 10)) == 1


def test_png_failure_releases_viewer_without_resetting_camera(rig, monkeypatch):
    save = wire.Image.Image.save
    locks = []

    def fail_once(image, *args, **kwargs):
        locks.append(rig.lock.locked())
        if len(locks) == 1:
            raise OSError("PNG unavailable")
        return save(image, *args, **kwargs)

    monkeypatch.setattr(wire.Image.Image, "save", fail_once)
    headers = {"Accept": wire.PREVIEW_PNG_TYPE}
    url = "/vd2/preview?display=od&od_roi=0,1,0,0"
    assert rig.client.get(url, headers=headers).status_code == 503
    retry = rig.client.get(url, headers=headers)
    assert retry.status_code == 200 and retry.mimetype == wire.PREVIEW_PNG_TYPE
    assert locks == [False, False]
    rig.coordinator.command_inout.assert_called_once_with("GetState")
    assert rig.reader.ReadLiveDisplay.call_count == 2


def test_stop_discards_inflight_encodes_for_owner_and_fallback(rig, monkeypatch):
    rig.api._mutation_payload = lambda _fields: ({}, None)
    rig.api._target = lambda *_: {}
    rig.api._approval_or_response = lambda *_: None
    ready = Barrier(3)
    release = Event()
    compress = wire.compress
    save = wire.Image.Image.save

    def suspend(fn):
        def encode(*args, **kwargs):
            ready.wait(timeout=5)
            assert release.wait(5)
            return fn(*args, **kwargs)

        return encode

    def command(name):
        if name == "StopLive":
            rig.state.update(state="ON", phase="idle")
            return None
        assert name == "GetState"
        return json.dumps(rig.state)

    rig.coordinator.command_inout.side_effect = command
    monkeypatch.setattr(wire, "compress", suspend(compress))
    monkeypatch.setattr(wire.Image.Image, "save", suspend(save))
    # Warm up the detector so either pending request can use the fallback.
    assert rig.client.get("/vd2/preview").json["frame_available"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_remote_read, rig)
        second = pool.submit(
            rig.client.application.test_client().get,
            "/vd2/preview",
            headers={"Accept": wire.PREVIEW_PNG_TYPE},
        )
        try:
            ready.wait(timeout=5)
            stop = rig.client.post("/vd2/command/StopAcquisition", json={})
            assert stop.status_code == 200
        finally:
            release.set()
        for read in (first, second):
            response = read.result(timeout=5)
            assert response.status_code == 200
            assert response.json == dict(
                success=True, frame_available=False, stream_state="no_valid_image"
            )
    rig.state.update(state="RUNNING", phase="live")
    rig.now += 1
    assert rig.client.get("/vd2/preview").json["frame_available"]
