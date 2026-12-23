"""In-memory pin checks and camera wire compatibility, Python 3.4."""
import hashlib
import hmac
import io
import struct
import unittest
from unittest.mock import patch
import zlib

from elyse_agent import camera_stream, supervision_vi_transport
from elyse_agent.telemetry_relay import canonical


class BoundedFile(io.BytesIO):
    def read(self, size=-1):
        if not 0 < size <= 65536:
            raise AssertionError('Expected bounded source reads')
        return io.BytesIO.read(self, size)


class TransportTests(unittest.TestCase):
    def test_pin_reads_all_blocks_and_rechecks_same_path(self):
        for size in (0, 1, 65535, 65536, 65537, 3 * 65536 + 7):
            content = b'A' * size
            expected = hashlib.sha256(content).hexdigest()
            changed = content[:-1] + b'B'
            with patch.object(supervision_vi_transport, 'open', create=True,
                              side_effect=[BoundedFile(content), BoundedFile(changed)]):
                supervision_vi_transport._pin('fixture.vi', expected)
                with self.assertRaisesRegex(RuntimeError, 'changed'):
                    supervision_vi_transport._pin('fixture.vi', expected)

    def test_mid_read_error_stops_pin_check(self):
        source = BoundedFile(b'A' * 65536)
        with patch.object(supervision_vi_transport, 'open', create=True, return_value=source):
            with patch.object(source, 'read', side_effect=[source.getvalue(), IOError('fixture')]):
                with self.assertRaisesRegex(IOError, 'fixture'):
                    supervision_vi_transport._pin('fixture.vi', hashlib.sha256(source.getvalue()).hexdigest())
        self.assertTrue(source.closed)

    def test_camera_is_byte_identical_to_original_envelope(self):
        key = b'K' * 32
        frame = dict(capture_session_id='a' * 32, source_session_id='b' * 32,
                     sequence=17, observed_utc='2026-12-22T03:04:05.001000Z',
                     width=1024, height=512, channel=2, source_age_seconds=0.25)
        pixels = bytes(range(256)) * 2048
        header = canonical(dict(frame=frame, stream_id='c' * 32, message_id=4,
                                nonce='d' * 32, codec='zlib_u8_v1'))
        for level in (0, 1):
            payload = zlib.compress(pixels, level)
            unsigned = (camera_stream.MAGIC + struct.pack('!II', len(header), len(payload))
                        + header + payload)
            expected = unsigned + hmac.new(key, unsigned, hashlib.sha256).digest()
            actual = camera_stream.encode_frame(frame, pixels, 'c' * 32, 4, 'd' * 32, key, level)
            self.assertEqual(expected, actual)
            stream = io.BytesIO(actual)
            stream.recv = stream.read
            decoded, data = camera_stream.receive_frame(stream, key)
            self.assertEqual(decoded['frame'], frame)
            self.assertEqual(data, pixels)
            stream.seek(0)
            with self.assertRaisesRegex(ValueError, 'authentication failed'):
                camera_stream.receive_frame(stream, b'X' * 32)
