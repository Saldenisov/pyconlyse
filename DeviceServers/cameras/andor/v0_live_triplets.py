"""Bounded, latest-only transport for Andor V0 preview."""

import struct
from uuid import uuid4

import numpy as np


LIVE_TRIPLET_ATTR = "v0_live_triplet"
TRIPLET_LENGTH = 3
MAX_WIDTH = 4096
_FORMAT = b"V0L1"
_HEADER = struct.Struct("<4s16sQ")
_ROWS = 1 + 2 * TRIPLET_LENGTH
MAX_PACKET_BYTES = _HEADER.size + _ROWS * MAX_WIDTH * 4
_EMPTY = np.zeros(1, dtype=np.uint8)


def decode_live_triplet(packet):
    """Return epoch/sequence, the wavelength axis, and three two-track frames."""
    data = bytes(packet)
    if data == b"\x00":
        return None
    if len(data) <= _HEADER.size or len(data) > MAX_PACKET_BYTES:
        raise ValueError("Invalid V0 live packet length")
    magic, epoch, sequence = _HEADER.unpack_from(data)
    if magic != _FORMAT or not sequence or (len(data) - _HEADER.size) % (4 * _ROWS):
        raise ValueError("Invalid V0 live packet format")
    rows = np.frombuffer(data, dtype="<f4", offset=_HEADER.size).reshape(_ROWS, -1)
    return (epoch, sequence), rows[0], rows[1:].reshape(TRIPLET_LENGTH, 2, -1)


class LiveTriplets:
    def __init__(self):
        self.reset()

    def reset(self):
        self.packet = _EMPTY
        self.epoch = uuid4().bytes
        self.sequence = 0
        self._frames = []
        self._axis = None
        self._next_frame = None

    def suspend(self):
        if self._next_frame is not None:
            self.reset()

    def accept(self, first, frames, wavelengths):
        """Publish the latest complete group and discard partial groups across SDK gaps."""
        axis = np.asarray(wavelengths, dtype="<f4")
        if not 0 < axis.size <= MAX_WIDTH or axis.ndim != 1 or not np.isfinite(axis).all():
            return None
        if first != self._next_frame or not np.array_equal(axis, self._axis):
            self._frames.clear()
            self._axis = axis.copy()
        newest = None
        for offset, frame in enumerate(frames):
            self._next_frame = first + offset + 1
            data = np.asarray(frame, dtype="<f4")
            if data.shape != (2, axis.size) or not np.isfinite(data).all():
                self._frames.clear()
                continue
            self._frames.append(data)
            if len(self._frames) == TRIPLET_LENGTH:
                self.sequence += 1
                newest = _HEADER.pack(_FORMAT, self.epoch, self.sequence) + np.vstack(
                    [axis, *self._frames]
                ).tobytes()
                self._frames.clear()
        if newest is not None:
            self.packet = np.frombuffer(newest, dtype=np.uint8).copy()
            return self.packet
        return None
