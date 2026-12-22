"""LeCroy WS10. A short VICP connection per operation leaves local controls available."""
from contextlib import contextmanager
from dataclasses import dataclass
import io
import math
import socket
import struct
import time

import numpy as np


HEADER = struct.Struct(">BBBBI")
MAX_BYTES = 64 * 1024 * 1024


def channel(value):
    name = str(value).strip().upper()
    if name not in ("C1", "C2", "C3", "C4"):
        raise ValueError("Expected C1, C2, C3 or C4")
    return name


@dataclass(frozen=True)
class Trace:
    t0: float
    dt: float
    volts: np.ndarray
    stamp: tuple
    adc: np.ndarray | None = None
    gain: float = 0
    offset: float = 0
    ceiling: float = 0


def decode_trace(reply, source):
    """Decode a DEF9 WF? ALL transfer without changing the instrument transfer settings."""
    marker = reply.find(b"#9", 0, 64)
    if marker < 0 or not reply[marker+2:marker+11].isdigit():
        raise ValueError("Expected DEF9 binary waveform")
    size = int(reply[marker+2:marker+11])
    start = marker + 11
    body = memoryview(reply)[start:start+size]
    if len(body) != size or size < 346 or reply[start+size:] not in (b"", b"\n", b"\r\n"):
        raise ValueError("Incomplete or unexpected waveform block")
    if body[:8] != b"WAVEDESC" or body[16:26] != b"LECROY_2_3":
        raise ValueError("Unsupported waveform template")
    endian = {b"\x01\x00": "<", b"\x00\x00": ">"}.get(bytes(body[34:36]))
    if not endian:
        raise ValueError("Unknown byte order")

    def get(fmt, offset):
        return struct.unpack_from(endian + fmt, body, offset)

    if get("h", 344)[0] != int(channel(source)[1]) - 1:
        raise ValueError("Waveform source does not match request")
    widths = get("10i", 36)
    count, _, first, last, fp, stride, _, segments = get("8i", 116)
    if not count:
        raise ValueError("No recorded trace on " + source)
    if segments != 1 or fp or stride != 1 or widths[7]:
        raise ValueError("Expected a complete, single-segment analog trace")
    kind = get("h", 32)[0]
    if (kind not in (0, 1) or min(widths) < 0 or widths[0] < 346 or sum(widths) != size
            or widths[6] != count * (1 + kind) or not 0 <= first <= last < count):
        raise ValueError("Inconsistent sample count or block lengths")
    gain, offset = get("ff", 156)
    dt, t0 = get("fd", 176)
    if not all(map(math.isfinite, (gain, offset, dt, t0))) or dt <= 0 or gain == 0:
        raise ValueError("Invalid trace calibration")
    raw = np.frombuffer(body, endian + ("i2" if kind else "i1"), count, sum(widths[:6]))
    volts = raw[first:last+1].astype(np.float64) * gain - offset
    return Trace(t0 + first * dt, dt, volts, get("d4Bh", 296),
                 raw[first:last+1].copy(), gain, offset, get("f", 164)[0])


class Session:
    def __init__(self, sock, timeout):
        self.sock, self.timeout, self.seq = sock, timeout, 0

    def _send(self, text):
        data = (text + "\n").encode("ascii")
        self.seq = self.seq % 255 + 1
        self.sock.settimeout(self.timeout)
        self.sock.sendall(HEADER.pack(0x81, 1, self.seq, 0, len(data)) + data)

    def _receive(self, length, deadline):
        result = bytearray()
        while len(result) < length:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("VICP reply timed out")
            self.sock.settimeout(remaining)
            part = self.sock.recv(min(length - len(result), 262144))
            if not part:
                raise ConnectionError("VICP response interrupted")
            result.extend(part)
        return result

    def _query(self, text):
        self._send(text)
        result = bytearray()
        deadline = time.monotonic() + self.timeout
        while True:
            flags, version, seq, _, n = HEADER.unpack(self._receive(8, deadline))
            if version != 1 or seq not in (0, self.seq) or not flags & 0x80:
                raise ValueError("Unexpected VICP response")
            if n > MAX_BYTES - len(result):
                raise ValueError("VICP reply exceeds transfer limit")
            result.extend(self._receive(n, deadline))
            if flags & 1:
                return bytes(result)

    def read(self, key):
        data = self._query(key + "?").decode("ascii").strip()
        if not data:
            raise ValueError("Empty response to " + key)
        # Both COMM_HEADER OFF and SHORT/LONG are encountered in the lab.
        parts = data.split(maxsplit=1)
        if len(parts) == 2 and parts[0][0] in "*ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            return parts[1]
        return data

    def number(self, key):
        return float(self.read(key).split()[0])

    def settings(self):
        trigger = self.read("TRSE")
        result = {
            "id": self.identity, "time_div_s": self.number("TDIV"),
            "trigger_delay_s": self.number("TRDL"), "mode": self.read("TRMD"),
            "trigger": trigger, "format": self.read("CFMT"),
            "transfer": self.read("WFSU"),
            "channels": {c: {"enabled": self.read(c + ":TRA") == "ON",
                              "volts_div": self.number(c + ":VDIV"),
                              "offset_v": self.number(c + ":OFST"),
                              "coupling": self.read(c + ":CPL"),
                              "attenuation": self.number(c + ":ATTN")}
                         for c in ("C1", "C2", "C3", "C4")},
        }
        parts = trigger.split(",")
        if parts[:2] == ["EDGE", "SR"] and len(parts) >= 3 and parts[2] in ("C1", "C2", "C3", "C4", "EX"):
            result["trigger_level_v"] = self.number(parts[2] + ":TRLV")
            result["trigger_slope"] = self.read(parts[2] + ":TRSL")
        return result

    def set_edge_source(self, source):
        source = channel(source)
        expected = "EDGE,SR," + source + ",HT,OFF"
        self._send("TRSE " + expected)
        actual = self.read("TRSE")
        if actual != expected:
            raise RuntimeError(f"Requested {expected}, read back {actual}")
        return actual

    def set_slope(self, source, value):
        key = channel(source) + ":TRSL"
        if value not in ("POS", "NEG"):
            raise ValueError("Expected POS or NEG")
        self._send(key + " " + value)
        actual = self.read(key)
        if actual != value:
            raise RuntimeError(f"Requested {value}, read back {actual}")
        return actual

    def waveform(self, source):
        source = channel(source)
        if self.read("CFMT").upper() not in ("DEF9,BYTE,BIN", "DEF9,WORD,BIN"):
            raise ValueError("Use DEF9,BYTE,BIN or DEF9,WORD,BIN on the scope")
        return decode_trace(self._query(source + ":WF? ALL"), source)

    def set_mode(self, mode):
        mode = mode.strip().upper()
        if mode not in ("STOP", "AUTO", "NORM", "SINGLE"):
            raise ValueError("Expected STOP, AUTO, NORM or SINGLE")
        self._send("TRMD " + mode)
        actual = self.read("TRMD")
        if actual != mode and not (mode == "SINGLE" and actual == "STOP"):
            raise RuntimeError(f"Requested {mode}, scope reports {actual}")
        return actual

    def set_number(self, key, value, source=None):
        value = float(value)
        if key in ("VDIV", "OFST", "TRLV"):
            prefix = channel(source) + ":"
        elif key in ("TDIV", "TRDL") and source is None:
            prefix = ""
        else:
            raise ValueError("Unsupported setting")
        if not math.isfinite(value) or (key in ("TDIV", "VDIV") and value <= 0):
            raise ValueError("Expected finite values and positive scales")
        self._send(f"{prefix}{key} {value:.12g}")
        actual = self.number(prefix + key)
        if not math.isclose(actual, value, rel_tol=1e-5, abs_tol=1e-15):
            raise RuntimeError(f"{prefix}{key} requested {value}, read back {actual}")
        return actual

    def set_trace(self, source, enabled):
        key = channel(source) + ":TRA"
        value = enabled.strip().upper()
        if value not in ("ON", "OFF"):
            raise ValueError("Expected ON or OFF")
        self._send(key + " " + value)
        actual = self.read(key)
        if actual != value:
            raise RuntimeError(f"{key} requested {value}, read back {actual}")
        return actual


@contextmanager
def connect(host, serial, *, port=1861, timeout=5.0):
    with socket.create_connection((host, port), timeout=timeout) as sock:
        scope = Session(sock, timeout)
        scope.identity = scope.read("*IDN")
        fields = scope.identity.split(",")
        if len(fields) != 4 or fields[:3] != ["LECROY", "WS10", serial]:
            raise RuntimeError("Unexpected oscilloscope identity: " + scope.identity)
        yield scope


def snapshot(scope, sources):
    """One frozen acquisition, with an independent calibrated axis for each channel."""
    names = [channel(c) for c in sources.split(",")]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate channels")
    if scope.read("TRMD") != "STOP":
        raise RuntimeError("Stop acquisition before requesting a synchronized snapshot")
    entries = {"instrument": scope.identity}
    stamp = None
    for name in names:
        if scope.read(name + ":TRA") != "ON":
            raise ValueError(f"{name} is disabled")
        trace = scope.waveform(name)
        if stamp is not None and trace.stamp != stamp:
            raise RuntimeError(f"{name} belongs to another acquisition. Acquire again.")
        stamp = trace.stamp
        entries[name + "_V"] = trace.volts
        entries[name + "_t0_s"] = trace.t0
        entries[name + "_dt_s"] = trace.dt
    if not stamp[-1] or scope.read("TRMD") != "STOP":
        raise RuntimeError("Missing timestamp or acquisition restarted")
    buffer = io.BytesIO()
    np.savez(buffer, trigger_time=stamp, **entries)
    return "application/x-npz", buffer.getvalue()
