import base64
import gzip
from io import BytesIO
import json
import struct
from threading import Lock
from types import SimpleNamespace

from flask import Blueprint, Flask
import numpy as np
from PIL import Image

from web.backend.vd2_coordinator_api import PREVIEW_MEDIA_TYPE, PREVIEW_PNG_TYPE, install_vd2_coordinator_routes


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
