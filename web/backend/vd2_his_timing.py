"""Frame cadence readback from native Hamamatsu HIS headers."""
import math
import struct
from pathlib import Path


def read_frame_timestamps_ms(path, frame_count):
    """Read timestamps from the 64-byte ITEX sequence headers."""
    if frame_count < 1:
        raise ValueError("At least one HIS frame is required")
    path = Path(path)
    size = path.stat().st_size
    timestamps = []
    with path.open("rb") as stream:
        offset = 0
        for _ in range(frame_count):
            stream.seek(offset)
            header = stream.read(64)
            if len(header) != 64 or header[:2] != b"IM":
                raise ValueError("Invalid HIS frame header")
            comments, width, height = struct.unpack_from("<HHH", header, 2)
            pixel_type = struct.unpack_from("<H", header, 12)[0]
            pixel_bytes = {1: 1, 2: 2, 3: 4}.get(pixel_type)
            if not width or not height or not pixel_bytes:
                raise ValueError("Unsupported HIS frame layout")
            timestamps.append(struct.unpack_from("<d", header, 22)[0])
            offset += 64 + comments + width * height * pixel_bytes
            if offset > size:
                raise ValueError("Truncated HIS frame data")
    if (any(not math.isfinite(timestamp) for timestamp in timestamps)
            or any(end <= start for start, end in zip(timestamps, timestamps[1:]))):
        raise ValueError("HIS frame timestamps do not increase")
    return timestamps


def read_frame_intervals_ms(path, frame_count):
    if frame_count < 2:
        raise ValueError("At least two HIS frames are required to verify cadence")
    timestamps = read_frame_timestamps_ms(path, frame_count)
    return [end - start for start, end in zip(timestamps, timestamps[1:])]


def validate_frame_rate(timestamps, rate_hz):
    """Validate the same timestamp values that will be stored in the H5."""
    if len(timestamps) < 2:
        raise ValueError("At least two HIS frames are required to verify cadence")
    intervals = [end - start for start, end in zip(timestamps, timestamps[1:])]
    expected = 1000.0 / rate_hz
    if any(abs(period - expected) > 5 for period in intervals):
        raise ValueError(
            f"Expected {expected:g} ms between frames; recorded {min(intervals):.3f} to {max(intervals):.3f} ms"
        )


def verify_frame_rate(path, frame_count, rate_hz):
    if frame_count < 2:
        raise ValueError("At least two HIS frames are required to verify cadence")
    validate_frame_rate(read_frame_timestamps_ms(path, frame_count), rate_hz)
