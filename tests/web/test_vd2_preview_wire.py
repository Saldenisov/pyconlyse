import gzip
import json
import struct

from flask import Flask
import numpy as np
import pytest

from web.backend.vd2_preview_wire import PREVIEW_MEDIA_TYPE, make_preview_response, scale_detector


@pytest.mark.parametrize("low, high", [(0, 65535), (401, 8794), (5, 6), (0, 0), (65535, 65535)])
def test_scale_matches_original_truncation_at_every_level(low, high):
    image = np.arange(low, high + 1, dtype="<u2").reshape(1, -1)
    expected = (((image - low) * (255.0 / (high - low))).astype(np.uint8).tobytes()
                if high != low else bytes(image.size))
    assert scale_detector(image, low, high) == expected


def test_repeated_local_and_remote_reads_of_same_frame_preserve_bytes_and_axes():
    app = Flask(__name__)
    preview = make_preview_response()
    payload = dict(received_at="stamp", width=640, height=508, frame_stamp=3,
                   calibration={"wavelengths": [500.1, 501.2], "timedelays": [0., 1.]})
    pixels = bytes(range(256)) * 1270
    for addr, encoding, compressed in [
        ("127.0.0.1", "gzip, br", False),
        ("10.0.0.17", "gzip, br", True),
        ("::1", "gzip", False),
        ("127.0.0.1", "identity;q=0, gzip", True),
        ("::ffff:127.0.0.1", "gzip", False),
        ("10.0.0.17", "identity", False),
    ]:
        headers = {"Accept": PREVIEW_MEDIA_TYPE, "Accept-Encoding": encoding}
        with app.test_request_context(headers=headers, environ_base={"REMOTE_ADDR": addr}):
            res = preview(payload, pixels)
            assert (res.headers.get("Content-Encoding") == "gzip") == compressed
            data = gzip.decompress(res.data) if compressed else res.data
            offset = 4 + struct.unpack_from("<I", data)[0]
            assert json.loads(data[4:offset]) == payload
            assert data[offset:] == pixels
    with app.test_request_context(headers={"X-VD2-Previous-Frame": "stamp"}):
        assert preview(payload, pixels).json["stream_state"] == "waiting_for_frame"
