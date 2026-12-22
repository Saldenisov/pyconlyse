"""Lossless VD2 display transport. No changes to raw camera data or recording."""
from base64 import b64encode
from gzip import compress
from io import BytesIO
import struct

from flask import Response, jsonify, request
import numpy as np
from PIL import Image


PREVIEW_MEDIA_TYPE = "application/vnd.pyconlyse.vd2-preview"
PREVIEW_PNG_TYPE = "application/vnd.pyconlyse.vd2-preview+png"


def scale_detector(image, low, high):
    """Match the original uint16 → float64 → uint8 truncation, once per level."""
    if high == low:
        return bytes(image.size)
    lut = np.empty(high + 1, dtype=np.uint8)
    lut[low:] = np.arange(high - low + 1) * (255.0 / (high - low))
    return lut[image].tobytes()


def scale_od(image, span):
    """Reserve zero for missing pixels. Keep physical mOD intact for profiles."""
    invalid = ~np.isfinite(image)
    scaled = image.copy()
    scaled[invalid] = 0
    scaled /= span
    np.clip(scaled, -1, 1, out=scaled)
    scaled *= 127
    scaled += 128
    np.rint(scaled, out=scaled)
    scaled[invalid] = 0
    return scaled.astype(np.uint8).tobytes()


def _prefer_identity(media_type):
    # For local binary displays compression delays each new frame. Remote
    # clients retain compression and explicit identity exclusions win.
    if media_type != PREVIEW_MEDIA_TYPE or request.remote_addr not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        return False
    encodings = dict(request.accept_encodings)
    return encodings.get("identity", encodings.get("*", 1)) > 0


def make_preview_response():
    """Cache only the latest payload and its wire variants per coordinator."""
    cached_preview_response = None
    cached_png = None

    def preview_response(payload, display):
        nonlocal cached_preview_response, cached_png
        if request.headers.get("X-VD2-Previous-Frame") == payload["received_at"]:
            return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
        # A plain */* request still gets the original JSON representation.
        media_type = next((mime for mime, quality in request.accept_mimetypes
                           if quality > 0 and mime in (PREVIEW_PNG_TYPE, PREVIEW_MEDIA_TYPE, "application/json")),
                          "application/json")
        gzip = (media_type != PREVIEW_PNG_TYPE and request.accept_encodings["gzip"] > 0
                and not _prefer_identity(media_type))
        # A concurrent reader may replace the cache between lookups.
        entry = cached_preview_response
        if entry is None or entry[0] is not payload or entry[1] is not display:
            entry = cached_preview_response = (payload, display, {})
        variants = entry[2]
        data, enc = variants.get((media_type, gzip), (None, None))
        if data is None:
            if media_type == "application/json":
                encoded = b64encode(display).decode("ascii")
                data = jsonify(dict(payload, pixels_b64=encoded)).get_data()
            else:
                metadata = jsonify(payload).get_data()
                if media_type == PREVIEW_PNG_TYPE:
                    # ROI metadata can differ across tabs viewing the exact same pixels.
                    size = (payload["width"], payload["height"])
                    png = cached_png
                    if png is None or png[0] is not display or png[1] != size:
                        image = Image.frombytes("L", size, display)
                        output = BytesIO()
                        image.save(output, format="PNG", compress_level=1)
                        png = cached_png = (display, size, output.getvalue())
                    display = png[2]
                data = struct.pack("<I", len(metadata)) + metadata + display
            if gzip:
                zipped = compress(data, compresslevel=1)
                if len(zipped) < len(data):
                    data, enc = zipped, "gzip"
            variants[media_type, gzip] = (data, enc)
        response = Response(data, mimetype=media_type)
        if enc:
            response.headers["Content-Encoding"] = enc
        response.headers["Cache-Control"] = "no-store"
        response.vary.update(("Accept", "Accept-Encoding", "X-VD2-Previous-Frame"))
        return response

    return preview_response
