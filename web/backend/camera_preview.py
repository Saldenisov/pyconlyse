"""Lossless byte-image transport for passive camera previews."""

import hashlib
from functools import lru_cache
from io import BytesIO

import numpy as np
from PIL import Image


@lru_cache(maxsize=8)
def _encode_rgb_png(pixels, width, height):
    output = BytesIO()
    Image.frombytes('RGB', (width, height), pixels).save(output, format='PNG', compress_level=1)
    return output.getvalue(), hashlib.sha256(pixels).hexdigest()


def encode_preview_png(image, width, height):
    """Encode Basler's stacked RGB bytes without a Python object per pixel.

    Tango exposes this byte camera as DevFloat. Refuse non-byte data rather
    than silently quantizing a scientific camera's original measurements.
    """
    array = np.asarray(image)
    width, height = int(width), int(height)
    if width <= 0 or height <= 0 or array.shape != (3 * height, width):
        raise ValueError('PNG preview requires a vertically stacked RGB camera image')
    if array.dtype.kind not in 'buif' or not np.isfinite(array).all():
        raise ValueError('PNG preview requires finite byte-valued pixels')
    if (array < 0).any() or (array > 255).any() or (array != np.rint(array)).any():
        raise ValueError('PNG preview requires byte-valued pixels; raw data was not converted')
    rgb = np.ascontiguousarray(array.reshape(3, height, width).transpose(1, 2, 0), dtype=np.uint8)
    return _encode_rgb_png(rgb.tobytes(), width, height)
