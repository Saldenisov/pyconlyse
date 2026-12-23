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
    # The first GET owns the camera lock while encoding. Three overlapping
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
