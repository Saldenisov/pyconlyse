"""Interleaved VD2 preview requests with fixed camera counters and synthetic pixels."""

import json
from pathlib import Path
import struct
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock

from flask import Blueprint, Flask
import numpy as np
from PIL import Image
import pytest

from DeviceServers.cameras.hamamatsu_streak.live_display import LIVE_DISPLAY_HEADER
from web.backend import vd2_coordinator_preview as preview
from web.backend.vd2_coordinator_api import PREVIEW_PNG_TYPE, install_vd2_coordinator_routes


@pytest.fixture
def rig(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web/backend"))
    app = Flask(__name__)
    routes = Blueprint("vd2", __name__, url_prefix="/vd2")
    routes.add_url_rule("/preview", view_func=lambda: None)
    routes.add_url_rule("/parameter/mcp_gain", endpoint="gain", methods=["POST"], view_func=lambda: None)
    routes.add_url_rule("/command/StopAcquisition", endpoint="stop", methods=["POST"], view_func=lambda: None)
    routes.add_url_rule("/refresh", endpoint="refresh", methods=["POST"], view_func=lambda: None)
    routes.add_url_rule("/state", endpoint="state", view_func=lambda: None)
    state = {
        "state": "RUNNING", "time_range": "1 us", "error": "",
        "values": {"delay_burst_mode": "On"},
        "live_display": {"available": True, "stream_id": "stream-1", "od": True,
                         "first_valid_frame": 2, "burst_first_frame": 1},
    }
    reader = Mock()
    reader.ReadPreviewFrame.return_value = ("vd2-preview-v1", struct.pack("<qqHHHH", 100, 8, 2, 1, 200, 300))
    header = LIVE_DISPLAY_HEADER.pack(100, 8, 2, 1, 1)
    reader.ReadLiveDisplay.return_value = ("vd2-live-display-v1", header + struct.pack("<ff", -3, 5))
    reader.ReadOpticalDensityFrames.return_value = ("vd2-od-means-v1", header + struct.pack("<ffff", 10, 10, 20, 20))
    coordinator = Mock()
    coordinator.command_inout.side_effect = lambda _: json.dumps(state)
    devices = {"coordinator": coordinator, "ccd": reader}
    paired = Mock()
    paired.preview_bruit.return_value = np.zeros((1, 2), dtype=np.float32)
    paired.status.return_value = {"active": True, "first_map_with_electrons": False}
    api = SimpleNamespace(
        pump_probe_vd2_api=routes, VD2_COORDINATOR_DEVICE="coordinator", VD2_COORDINATOR_CCD="ccd",
        DeviceProxy=devices.__getitem__, _preview_lock=Lock(), _preparation_lock=Lock(),
        _serialized_vd2_mutation=lambda fn: fn, _protocol_hardware_phase=lambda: "idle",
        tango_optics=SimpleNamespace(VD2_GRATING_BLAZE_NM={}), _control_error=str,
        camera_serialization_timeout=lambda error: False, _paired_acquisition=paired, _alignment_readout=Mock(),
    )
    install_vd2_coordinator_routes(api)
    app.register_blueprint(routes)
    rig = SimpleNamespace(client=app.test_client(), now=0., state=state, reader=reader, coordinator=coordinator,
                          paired=paired, lock=api._preview_lock, header=header, api=api)
    monkeypatch.setattr("web.backend.vd2_coordinator_api.monotonic", lambda: rig.now)
    return rig


def test_interleaved_rois_share_pixel_encoding_but_recheck_camera(rig, monkeypatch):
    profiles = Mock(wraps=preview.display_od_profiles)
    monkeypatch.setattr(preview, "display_od_profiles", profiles)
    save = Image.Image.save
    encodes = []

    def record_png(image, *args, **kwargs):
        encodes.append(image.tobytes())
        return save(image, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", record_png)

    def read(index):
        response = rig.client.get(f"/vd2/preview?display=od&od_roi={index},{index},0,0",
                                  headers={"Accept": PREVIEW_PNG_TYPE})
        assert response.mimetype == PREVIEW_PNG_TYPE
        end = 4 + struct.unpack_from("<I", response.data)[0]
        return json.loads(response.data[4:end]), response.data[end:]

    first, png = read(0)
    second, other_png = read(1)
    assert png == other_png
    assert first["received_at"] == second["received_at"]
    assert first["od_profiles"]["spectrum"] == [-3]
    assert second["od_profiles"]["spectrum"] == [5]
    assert read(0) == (first, png) and read(1) == (second, png)
    assert profiles.call_count == 2 and len(encodes) == 1
    assert rig.reader.ReadLiveDisplay.call_count == 4
    rig.coordinator.command_inout.assert_called_once_with("GetState")

    rig.now = .31
    rig.state["live_display"]["stream_id"] = "stream-2"
    rig.reader.ReadLiveDisplay.return_value = ("vd2-live-display-v1", rig.header + struct.pack("<ff", 77, 99))
    latest, latest_png = read(0)
    assert latest_png != png and latest["od_profiles"]["spectrum"] == [77]
    assert profiles.call_count == 3 and len(encodes) == 2


def test_contention_fallback_expires_from_first_observation(rig):
    raw = "/vd2/preview"
    first = rig.client.get(raw).json
    rig.now = .29
    assert rig.client.get(raw).json == first
    with rig.lock:
        rig.now = .399
        assert rig.client.get(raw).json == first
        assert not rig.client.get(raw + "?display=od").json["frame_available"]
        rig.now = .4
        assert not rig.client.get(raw).json["frame_available"]
    assert rig.reader.ReadPreviewFrame.call_count == 2


@pytest.mark.parametrize("event", ["disconnect", "idle", "pending", "fault", "empty", "truncated"])
def test_failed_or_unavailable_preview_cannot_return_stale_pixels_under_contention(rig, event):
    raw = "/vd2/preview"
    first = rig.client.get(raw).json
    rig.now = .31
    if event == "disconnect":
        rig.reader.ReadPreviewFrame.side_effect = RuntimeError("offline")
    elif event == "pending":
        rig.state["preview_configuration_pending"] = True
    elif event in {"fault", "idle"}:
        rig.state["state"] = "FAULT" if event == "fault" else "ON"
    else:
        rig.reader.ReadPreviewFrame.return_value = ("vd2-preview-v1", b"" if event == "empty" else b"bad")
    response = rig.client.get(raw)
    if event in {"disconnect", "fault", "truncated"}:
        assert response.status_code == 503
    else:
        assert response.status_code == 200 and not response.json["frame_available"]
    with rig.lock:
        assert not rig.client.get(raw).json["frame_available"]
    rig.now = .62
    rig.state.update(state="RUNNING", preview_configuration_pending=False)
    rig.reader.ReadPreviewFrame.side_effect = None
    rig.reader.ReadPreviewFrame.return_value = ("vd2-preview-v1", struct.pack("<qqHHHH", 100, 8, 2, 1, 555, 500))
    recovered = rig.client.get(raw, headers={"X-VD2-Previous-Frame": first["received_at"]}).json
    assert recovered["frame_available"] and recovered["peak_counts"] == 555


def test_paired_od_revalidates_dark_and_phase_and_never_replays_a_lost_pair(rig):
    rig.state["live_display"]["paired"] = True
    url = "/vd2/preview?display=od&od_method=mean&od_roi=0,1,0,0"
    first = rig.client.get(url).json
    assert first["od_profiles"]["spectrum"] == [301.03, 301.03]
    rig.reader.ReadOpticalDensityFrames.assert_called_once_with([1, 1, 0, 2, 1])
    rig.paired.preview_bruit.return_value = np.full((1, 2), 5, dtype=np.float32)
    replaced = rig.client.get(url).json
    assert replaced["od_profiles"]["spectrum"] == [477.121, 477.121]
    rig.paired.status.return_value["first_map_with_electrons"] = True
    rig.reader.ReadOpticalDensityFrames.return_value = ("vd2-live-phase-lost", b"")
    interrupted = rig.client.get(url).json
    assert not interrupted["frame_available"] and "interrupted" in interrupted["display_message"]
    rig.reader.ReadOpticalDensityFrames.assert_called_with([1, 1, 1, 2, 1])
    rig.paired.status.return_value["active"] = False
    assert not rig.client.get(url).json["frame_available"]
    assert rig.reader.ReadOpticalDensityFrames.call_count == 3


def test_truncated_reduced_map_cannot_hit_valid_cached_frame(rig):
    url = "/vd2/preview?display=od"
    assert rig.client.get(url).json["frame_available"]
    rig.reader.ReadLiveDisplay.return_value = ("vd2-live-display-v1", rig.header)
    assert rig.client.get(url).status_code == 503


@pytest.mark.parametrize("final", [{"active": False}, {"active": True, "first_map_with_electrons": None}])
def test_paired_stop_or_unknown_phase_after_dark_lookup_prevents_camera_read(rig, final):
    rig.state["live_display"]["paired"] = True
    rig.paired.status.side_effect = [{"active": True}, final]
    result = rig.client.get("/vd2/preview?display=od&od_method=mean").json
    assert not result["frame_available"]
    assert result["od_background"] == {"status": "waiting", "can_measure": False}
    rig.reader.ReadOpticalDensityFrames.assert_not_called()


def test_counts_survive_profile_disconnect_but_next_poll_reconnects(rig, monkeypatch):
    stamp = preview.datetime.now(preview.timezone.utc)
    monkeypatch.setattr(preview, "datetime", SimpleNamespace(now=lambda tz: stamp))
    rig.state["live_display"]["paired"] = True
    url = "/vd2/preview?od_method=mean&od_average=1&od_roi=0,1,0,0"
    rig.reader.ReadOpticalDensityFrames.side_effect = RuntimeError("offline")
    counts = rig.client.get(url).json
    assert counts["frame_available"] and counts["od_profile_message"] == "offline"
    assert "od_profiles" not in counts
    rig.reader.ReadOpticalDensityFrames.side_effect = None
    recovered = rig.client.get(url, headers={"X-VD2-Previous-Frame": counts["received_at"]}).json
    assert "od_profiles" in recovered, recovered.get("od_profile_message")
    assert recovered["od_profiles"]["spectrum"] == [301.03, 301.03]
    assert rig.coordinator.command_inout.call_count == 2
    assert rig.reader.ReadOpticalDensityFrames.call_count == 2


def test_stop_live_clears_a_late_preview_without_waiting_for_frame_io(rig):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started, release = Event(), Event()
    rig.api._mutation_payload = lambda _fields: ({}, None)
    rig.api._target = lambda *_: {}
    rig.api._approval_or_response = lambda *_: None
    original = rig.reader.ReadPreviewFrame.return_value

    def late_frame():
        started.set()
        assert release.wait(5)
        return original

    def command(name):
        if name == "StopLive":
            rig.state.update(state="ON", phase="idle")
            return None
        assert name == "GetState"
        return json.dumps(rig.state)

    rig.coordinator.command_inout.side_effect = command
    rig.reader.ReadPreviewFrame.side_effect = late_frame
    with ThreadPoolExecutor(max_workers=1) as pool:
        read = pool.submit(rig.client.application.test_client().get, "/vd2/preview")
        assert started.wait(5)
        try:
            stop = rig.client.post("/vd2/command/StopAcquisition", json={})
            assert stop.status_code == 200, stop.json
            rig.api._alignment_readout.end_stream.assert_called_once_with()
        finally:
            release.set()
        late = read.result(timeout=5)
        assert late.status_code == 200
        assert late.json == dict(
            success=True, frame_available=False, stream_state="no_valid_image"
        )
    assert rig.api._alignment_readout.end_stream.call_count == 2
    # A busy preview reader must not find the late frame in the fallback cache.
    with rig.lock:
        assert not rig.client.get("/vd2/preview").json["frame_available"]
    assert rig.reader.ReadPreviewFrame.call_count == 1
