import io
import struct
from unittest.mock import Mock

import numpy as np
import pytest

from DeviceServers.instruments.lecroy.wavesurfer import HEADER, Session, Trace, decode_trace, snapshot


def block(endian="<", kind=0):
    body = bytearray(346)
    body[:8] = b"WAVEDESC"
    body[16:26] = b"LECROY_2_3"
    struct.pack_into(endian+"hhi", body, 32, kind, int(endian == "<"), 346)
    struct.pack_into(endian+"i", body, 60, 4*(kind+1))
    struct.pack_into(endian+"8i", body, 116, 4, 4, 1, 3, 0, 1, 0, 1)
    struct.pack_into(endian+"ff", body, 156, 0.25, 1)
    struct.pack_into(endian+"fd", body, 176, 0.5, -1.5)
    struct.pack_into(endian+"h", body, 344, 2)
    body.extend(struct.pack(endian + ("4h" if kind else "4b"), 0, -4, 0, 8))
    return f"C3:WF ALL,#9{len(body):09d}".encode() + body + b"\n"


@pytest.mark.parametrize("endian", ["<", ">"])
@pytest.mark.parametrize("kind", [0, 1])
def test_calibrated_axis_and_valid_window(endian, kind):
    trace = decode_trace(block(endian, kind), "C3")
    assert trace.t0 == -1 and trace.dt == 0.5
    np.testing.assert_array_equal(trace.volts, [-2, -1, 1])


def test_reject_invalid_or_wrong_channel():
    for payload in (block()[:-3], b"", block().replace(b"WAVEDESC", b"INVALID!")):
        with pytest.raises(ValueError):
            decode_trace(payload, "C3")
    with pytest.raises(ValueError, match="source"):
        decode_trace(block(), "C2")


def test_fragmented_vicp_reply():
    sock = Mock()
    buf = io.BytesIO(HEADER.pack(128, 1, 1, 0, 5) + b"TRMD " + HEADER.pack(129, 1, 1, 0, 5) + b"STOP\n")
    sock.recv.side_effect = lambda n: buf.read(min(n, 2))
    assert Session(sock, 2).read("TRMD") == "STOP"


def test_reject_incomplete_vicp_and_stale_sequence():
    for payload in (b"", HEADER.pack(129, 1, 8, 0, 0), HEADER.pack(129, 1, 1, 0, 2**31)):
        sock = Mock()
        sock.recv.return_value = payload
        with pytest.raises((ConnectionError, ValueError)):
            Session(sock, 2).read("TRMD")


def test_write_validation_and_actual_readback():
    sock = Mock()
    s = Session(sock, 1)
    for bad in (0, -1, np.inf, np.nan):
        with pytest.raises(ValueError):
            s.set_number("TDIV", bad)
    with pytest.raises(ValueError):
        s.set_trace("C1;STOP", "ON")
    with pytest.raises(ValueError):
        s.set_mode("AUTO;STOP")
    sock.sendall.assert_not_called()
    s.number = Mock(return_value=0.1)
    with pytest.raises(RuntimeError, match="read back"):
        s.set_number("VDIV", 0.2, "C2")


def test_prevent_cross_trigger_pairing():
    s = Mock(identity="WS10")
    s.read.side_effect = lambda name: "STOP" if name == "TRMD" else "ON"
    a = Trace(0, 1, np.ones(3), (0, 0, 0, 1, 1, 2026))
    b = Trace(0, 1, np.ones(2), (1, 0, 0, 1, 1, 2026))
    s.waveform.side_effect = [a, b, a, a]
    with pytest.raises(RuntimeError, match="another acquisition"):
        snapshot(s, "C2,C3")
    fmt, data = snapshot(s, "C2,C3")
    assert fmt == "application/x-npz"
    with np.load(io.BytesIO(data)) as archive:
        np.testing.assert_array_equal(archive["C2_V"], archive["C3_V"])
    s.read.side_effect = None
    s.read.return_value = "AUTO"
    with pytest.raises(RuntimeError, match="Stop acquisition"):
        snapshot(s, "C2")
