"""Lossless VD2 display transport. No changes to raw camera data or recording."""
from base64 import b64encode
from gzip import compress
from io import BytesIO
import struct
from threading import Lock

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


def _display_blocks(image, display):
    """Reuse a local float buffer for about 128 KiB of camera rows at a time."""
    if not image.size:
        return
    rows = max(1, 32_768 // image[0].size)
    scratch = np.empty_like(image[:rows])
    for start in range(0, len(image), rows):
        block = image[start:start + rows]
        scaled = scratch[:len(block)]
        np.copyto(scaled, block)
        yield scaled, display[start:start + rows]


def scale_average(image, low, high):
    """Truncate rolling-average counts after applying the full-frame range."""
    if not high > low:
        return bytes(image.size)
    display = np.empty(image.shape, dtype=np.uint8)
    factor = 255.0 / (high - low)
    for scaled, target in _display_blocks(image, display):
        scaled -= low
        scaled *= factor
        target[:] = scaled
    return display.tobytes()


def scale_od(image, span):
    """Reserve zero for missing pixels. Keep physical mOD intact for profiles."""
    display = np.empty(image.shape, dtype=np.uint8)
    for scaled, target in _display_blocks(image, display):
        invalid = ~np.isfinite(scaled)
        missing = invalid.any()
        if missing:
            scaled[invalid] = 0
        scaled /= span
        np.clip(scaled, -1, 1, out=scaled)
        scaled *= 127
        scaled += 128
        np.rint(scaled, out=scaled)
        if missing:
            scaled[invalid] = 0
        target[:] = scaled
    return display.tobytes()


def _prefer_identity(media_type):
    # For local binary displays compression delays each new frame. Remote
    # clients retain compression and explicit identity exclusions win.
    if media_type != PREVIEW_MEDIA_TYPE or request.remote_addr not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        return False
    encodings = dict(request.accept_encodings)
    return encodings.get("identity", encodings.get("*", 1)) > 0


class _WireVariant:
    """One representation of immutable pixels, with the most recent metadata."""

    def __init__(self):
        self.lock = Lock()
        self.payload = None
        self.result = None
        self.png = None

    def encode(self, payload, display, media_type, gzip):
        with self.lock:
            if self.payload is payload:
                return self.result
            if media_type == "application/json":
                encoded = b64encode(display).decode("ascii")
                data = jsonify(dict(payload, pixels_b64=encoded)).get_data()
            else:
                metadata = jsonify(payload).get_data()
                if media_type == PREVIEW_PNG_TYPE:
                    # ROI metadata can differ across tabs viewing the exact same pixels.
                    size = (payload["width"], payload["height"])
                    if self.png is None or self.png[0] != size:
                        image = Image.frombytes("L", size, display)
                        output = BytesIO()
                        image.save(output, format="PNG", compress_level=1)
                        self.png = (size, output.getvalue())
                    display = self.png[1]
                data = struct.pack("<I", len(metadata)) + metadata + display
            enc = None
            if gzip:
                zipped = compress(data, compresslevel=1)
                if len(zipped) < len(data):
                    data, enc = zipped, "gzip"
            self.result = (data, enc)
            self.payload = payload
            return self.result


def make_preview_response():
    """Cache only the latest display and its wire variants per coordinator."""
    cache_lock = Lock()
    cached_display = None
    variants = {}

    def preview_response(payload, display):
        nonlocal cached_display
        if request.headers.get("X-VD2-Previous-Frame") == payload["received_at"]:
            return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
        # A plain */* request still gets the original JSON representation.
        media_type = next((mime for mime, quality in request.accept_mimetypes
                           if quality > 0 and mime in (PREVIEW_PNG_TYPE, PREVIEW_MEDIA_TYPE, "application/json")),
                          "application/json")
        gzip = (media_type != PREVIEW_PNG_TYPE and request.accept_encodings["gzip"] > 0
                and not _prefer_identity(media_type))
        # Detector fallback readers bypass the camera lock. Share only the
        # requested encoding, so new frames and other formats need not wait.
        key = (media_type, gzip)
        with cache_lock:
            if cached_display is not display:
                cached_display = display
                variants.clear()
            if key not in variants:
                variants[key] = _WireVariant()
            variant = variants[key]
        data, enc = variant.encode(payload, display, media_type, gzip)
        response = Response(data, mimetype=media_type)
        if enc:
            response.headers["Content-Encoding"] = enc
        response.headers["Cache-Control"] = "no-store"
        response.vary.update(("Accept", "Accept-Encoding", "X-VD2-Previous-Frame"))
        return response

    return preview_response
