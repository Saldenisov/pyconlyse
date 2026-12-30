"""Keep detector layout, pixel bytes and digest checks consistent across H5 writers."""

from hashlib import sha256

import numpy as np


def create_raw_dataset(handle, count, shape, dtype=np.float64):
    if len(shape) != 2 or not all(shape):
        raise ValueError("Expected nonempty 2D detector maps")
    height, width = shape
    # Complete each chunk before the next map. Never recompress earlier frames.
    rows = min(height, max(1, 262144 // (np.dtype(dtype).itemsize * width)))
    return handle.create_dataset(
        "raw_data",
        shape=(count, *shape),
        dtype=dtype,
        chunks=(1, rows, width),
        shuffle=True,
        compression="gzip",
        compression_opts=4,
    )


def copy_verified_maps(source, output, count, *, check=None, progress=None):
    """Check original bytes before writing. Callbacks must not retain the frame."""
    raw, hashes = source["raw_data"], source["raw_sha256"]
    if raw.ndim != 3 or len(raw) != count or hashes.shape != (count,):
        raise ValueError("VD2 detector maps and frame hashes have different counts")
    if raw.dtype.kind not in "biuf":
        raise ValueError("Expected numeric VD2 detector maps")
    for key in ("wavelengths", "timedelays"):
        source.copy(key, output)
    data = create_raw_dataset(output, count, raw.shape[1:], dtype=raw.dtype)
    frame = np.empty(raw.shape[1:], dtype=raw.dtype)
    for start in range(0, count, 1024):
        for i, digest in enumerate(hashes[start : start + 1024], start):
            raw.read_direct(frame, source_sel=np.s_[i, :, :])
            if sha256(frame).hexdigest().encode("ascii") != digest:
                raise ValueError(f"VD2 frame {i} does not match its stored digest")
            if check is not None:
                check(i, frame)
            data[i] = frame
            if progress is not None:
                progress(i + 1, count)


def write_float_map(data, index, plane):
    """Keep the original NumPy cast except for integers exactly representable in float64."""
    if plane.shape != data.shape[1:]:
        raise ValueError(f"Map {index + 1} has inconsistent dimensions")
    # HDF5 converts small integer counts directly into the output chunks.
    # Avoid a contiguous float64 copy for both native and transposed input.
    native = plane.dtype.kind in "iu" and plane.dtype.itemsize <= 4
    if plane.flags.c_contiguous and (native or plane.dtype == np.dtype(float)):
        data[index] = plane
        return
    rows = data.chunks[1]
    for start in range(0, len(plane), rows):
        part = slice(start, start + rows)
        data[index, part, :] = np.ascontiguousarray(
            plane[part], dtype=None if native else float
        )


def copy_legacy_maps(source, output, info, progress=None):
    """Normalize legacy maps to float64 in the detector reader's axis order."""
    raw = source["raw_data"]
    shape = len(info.wavelengths), len(info.timedelays)
    for key in ("wavelengths", "timedelays"):
        output[key] = np.asarray(getattr(info, key), dtype=float)
    data = create_raw_dataset(output, len(raw), shape)
    # A square map is time-first by convention. Keep its original storage
    # order so H5Opener will transpose it exactly once on every read.
    transpose = raw.shape[1:] != shape
    frame = np.empty(raw.shape[1:], dtype=raw.dtype)
    for i in range(len(raw)):
        raw.read_direct(frame, source_sel=np.s_[i, :, :])
        write_float_map(data, i, frame.T if transpose else frame)
        if progress is not None:
            progress(i + 1, len(raw))
