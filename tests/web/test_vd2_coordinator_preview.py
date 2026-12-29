import base64
import gzip
from io import BytesIO
import json
import struct
import sys
from threading import Lock
from types import SimpleNamespace

from flask import Blueprint, Flask
import numpy as np
import pytest
from PIL import Image

from DeviceServers.cameras.hamamatsu_streak.live_display import LIVE_DISPLAY_HEADER, reduce_live_display
from web.backend.vd2_coordinator_api import PREVIEW_MEDIA_TYPE, PREVIEW_PNG_TYPE, install_vd2_coordinator_routes


@pytest.mark.usefixtures("vd2_preview_backend")
def test_direct_preview_binary_pixels_match_json_and_wait_for_a_new_frame():
    app = Flask(__name__)
    routes = Blueprint("vd2", __name__, url_prefix="/vd2")
    routes.add_url_rule("/preview", view_func=lambda: None)
    coordinator = SimpleNamespace(
        command_inout=lambda command: json.dumps({"state": "RUNNING", "time_range": "50 us", "error": ""}),
    )
    pixels = np.array([[300, 450], [600, 900]], dtype="<u2").tobytes()
    ccd = SimpleNamespace(
        ReadPreviewFrame=lambda: ("vd2-preview-v1", struct.pack("<qqHH", 1_500_000, 42, 2, 2) + pixels),
    )
    devices = {"coordinator": coordinator, "ccd": ccd}
    for device in devices.values():
        device.set_timeout_millis = lambda timeout: None
    install_vd2_coordinator_routes(SimpleNamespace(
        pump_probe_vd2_api=routes, VD2_COORDINATOR_DEVICE="coordinator", VD2_COORDINATOR_CCD="ccd",
        DeviceProxy=devices.__getitem__, _preview_lock=Lock(), _preparation_lock=Lock(),
        _serialized_vd2_mutation=lambda fn: fn, _protocol_hardware_phase=lambda: "idle",
        tango_optics=SimpleNamespace(VD2_GRATING_BLAZE_NM={}), _control_error=str,
        camera_serialization_timeout=lambda error: False,
    ))
    app.register_blueprint(routes)
    client = app.test_client()
    legacy = client.get("/vd2/preview", headers={"Accept": "*/*"}).json
    packed = client.get("/vd2/preview", headers={"Accept": PREVIEW_MEDIA_TYPE, "Accept-Encoding": "gzip"})
    assert packed.mimetype == PREVIEW_MEDIA_TYPE
    data = gzip.decompress(packed.data) if packed.headers.get("Content-Encoding") == "gzip" else packed.data
    offset = 4 + struct.unpack_from("<I", data)[0]
    encoded = legacy.pop("pixels_b64")
    assert json.loads(data[4:offset]) == legacy
    assert data[offset:] == base64.b64decode(encoded) == bytes([0, 63, 127, 255])
    assert legacy["camera_timestamp_us"] == 1_500_000
    png = client.get("/vd2/preview", headers={
        "Accept": f"{PREVIEW_PNG_TYPE}, {PREVIEW_MEDIA_TYPE};q=0.9", "Accept-Encoding": "gzip",
    })
    assert png.mimetype == PREVIEW_PNG_TYPE
    assert "Content-Encoding" not in png.headers
    png_offset = 4 + struct.unpack_from("<I", png.data)[0]
    assert json.loads(png.data[4:png_offset]) == legacy
    with Image.open(BytesIO(png.data[png_offset:])) as image:
        assert image.mode == "L" and image.tobytes() == data[offset:]
    duplicate = client.get("/vd2/preview", headers={
        "Accept": PREVIEW_PNG_TYPE, "X-VD2-Previous-Frame": legacy["received_at"],
    })
    assert duplicate.json == {"success": True, "frame_available": False, "stream_state": "waiting_for_frame"}



def test_live_display_reduces_complete_pairs_before_calculating_od():
    frames = [
        (idx, 0, (idx * 100_000, idx, np.array([[counts, 0]], dtype=np.uint16)))
        for idx, counts in enumerate((10, 100, 20, 20, 255), 1)
    ]
    frame, count, od = reduce_live_display(frames, 2, 1, True, 0)
    assert frame[1] == 4 and count == 2
    np.testing.assert_allclose(od, [[1000 * np.log10(120 / 30), np.nan]], rtol=1e-6)

    _, count, cropped = reduce_live_display(frames, 2, 1, True, 2)
    assert count == 1
    np.testing.assert_array_equal(cropped, [[0, np.nan]])

    _, _, inverse = reduce_live_display(frames, 2, 1, False, 0)
    np.testing.assert_allclose(inverse, -od, atol=1e-4)

    _, count, counts = reduce_live_display(frames, 3, 0, True, 0)
    assert count == 3
    np.testing.assert_allclose(counts, [[(20 + 20 + 255) / 3, 0]])


@pytest.mark.parametrize("recording", [False, True])
@pytest.mark.usefixtures("vd2_preview_backend")
def test_live_od_preview_keeps_raw_alignment_and_paired_phase(monkeypatch, recording):
    app = Flask(__name__)
    routes = Blueprint("vd2", __name__, url_prefix="/vd2")
    routes.add_url_rule("/preview", view_func=lambda: None)
    state = {
        "state": "RUNNING", "time_range": "1 us", "error": "",
        "values": {"delay_burst_mode": "On"},
        "live_display": {"available": not recording, "paired": recording, "burst_first_abs": not recording,
                         "burst_first_frame": 1, "first_valid_frame": 0},
        "preview_configuration": {"optics": {"wavelength_nm": 500}},
    }
    settings_seen = []
    observed = []
    raw_counts = np.array([[300, 450], [600, 900]], dtype="<u2")
    monkeypatch.setitem(sys.modules, "vd2_direct_recording", SimpleNamespace(
        recording_axes=lambda config: (None, ([499, 501], "spectral", [0, 1]), np.array([0, 1]), {"unit": "us"}),
        reference_calibration_key=lambda axes, config: "reference",
    ))

    def live_display(settings):
        settings_seen.append(settings)
        pixels = np.array([[-50, 0], [50, np.nan]], dtype="<f4")
        return "vd2-live-display-v1", LIVE_DISPLAY_HEADER.pack(1_500_000, 42, 2, 2, 3) + pixels.tobytes()

    devices = {
        "coordinator": SimpleNamespace(command_inout=lambda command: json.dumps(state)),
        "ccd": SimpleNamespace(
            ReadLiveDisplay=live_display,
            ReadPreviewFrame=lambda: ("vd2-preview-v1", struct.pack("<qqHH", 1_500_000, 42, 2, 2)
                                      + raw_counts.tobytes()),
        ),
    }
    for device in devices.values():
        device.set_timeout_millis = lambda timeout: None
    install_vd2_coordinator_routes(SimpleNamespace(
        pump_probe_vd2_api=routes, VD2_COORDINATOR_DEVICE="coordinator", VD2_COORDINATOR_CCD="ccd",
        DeviceProxy=devices.__getitem__, _preview_lock=Lock(), _preparation_lock=Lock(),
        _serialized_vd2_mutation=lambda fn: fn, _protocol_hardware_phase=lambda: "idle",
        tango_optics=SimpleNamespace(VD2_GRATING_BLAZE_NM={}), _control_error=str,
        camera_serialization_timeout=lambda error: False,
        alignment_calibration_key=lambda config, width, height: "axes",
        _alignment_readout=SimpleNamespace(observe=lambda meta, now, pixels: observed.append((meta, pixels))),
        _paired_acquisition=SimpleNamespace(status=lambda: {"active": recording, "first_map_with_electrons": True}),
    ))
    app.register_blueprint(routes)
    client = app.test_client()
    request = "/vd2/preview?display=od&average=5&first_abs=0&span=50&alignment=1"
    payload = client.get(request).json
    assert settings_seen == [[5, 1, 1, 0]]
    assert payload["calibration"]["reference_calibration_key"] == "reference"
    assert payload["alignment_frame_id"] == observed[0][0]["received_at"]
    np.testing.assert_array_equal(observed[0][1], raw_counts)
    assert payload["display_mode"] == "od" and payload["average_samples"] == 3
    assert base64.b64decode(payload["pixels_b64"]) == bytes([1, 128, 255, 0])

    # ROI profiles retain signed physical values even when the PNG range clips them.
    profiles = client.get(request + "&od_roi=0,1,0,1&span=10").json["od_profiles"]
    assert profiles == {"bounds": [0, 1, 0, 1], "spectrum": [0, 0], "kinetics": [-25, 50]}
    missing = client.get(request + "&od_roi=1,1,1,1").json["od_profiles"]
    assert missing == {"bounds": [1, 1, 1, 1], "spectrum": [None], "kinetics": [None]}
    assert client.get(request + "&od_roi=1,0,0,1").status_code == 400

    devices["ccd"].ReadLiveDisplay = lambda settings: ("vd2-live-phase-lost", b"")
    payload = client.get(request).json
    assert not payload["frame_available"]
    assert "Burst timing was interrupted" in payload["display_message"]
