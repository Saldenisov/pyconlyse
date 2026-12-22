"""Klystron trim, Python 3.4. No device discovery or I/O on import.

The installed Acquisition owner must provide an exclusive session shared
with the ON/OFF procedures. No independent COM or VISA fallback.
"""
import hashlib
import hmac
import json
import math
import threading
import time
import uuid

from .runtime_identity import valid_hex


# Milliamps preserve the saved 13.73 A origin. These are VI defaults,
# not certified limits. The approved interval may only narrow this window.
REFERENCES = {1: ("00479", 13730), 2: ("00289", 20900), 3: ("00483", 15100)}
STEP = 100
RADIUS = 1000


def signature(key, direction, nonce, body):
    if not valid_hex(nonce, 32):
        raise ValueError("Invalid nonce")
    prefix = ("ELYSE-FOCALES-1\n" + direction + "\n" + nonce + "\n").encode("ascii")
    return hmac.new(key, prefix + body, hashlib.sha256).hexdigest()


def validate_request(data):
    if type(data) is not dict or type(data.get("channel")) is not int or data["channel"] not in REFERENCES:
        raise ValueError("Select Focale 1, 2 or 3")
    fields = {"action", "channel"}
    if data.get("action") == "step":
        fields.update(("expected_ma", "direction", "ticket"))
        if (type(data.get("direction")) is not int or data["direction"] not in (-1, 1)
                or type(data.get("expected_ma")) is not int or not valid_hex(data.get("ticket"), 32)):
            raise ValueError("Invalid trim request")
        target = data["expected_ma"] + data["direction"] * STEP
        if max(abs(x - REFERENCES[data["channel"]][1]) for x in (target, data["expected_ma"])) > RADIUS:
            raise ValueError("Outside the fixed trim window")
    elif data.get("action") != "read":
        raise ValueError("Unknown focal action")
    if set(data) != fields:
        raise ValueError("Unexpected focal parameters")


def read_supply(port, channel):
    identity = [s.strip() for s in port.query("*IDN?").split(",")]
    serial = REFERENCES[channel][0]
    if len(identity) != 4 or identity[:2] != ["CHROMA", "62024P-100-50"] or identity[3] != serial:
        raise RuntimeError("Wrong supply identity")
    enabled = port.query("CONF:OUTP?").strip().upper()
    current = float(port.query("SOUR:CURR?")) * 1000
    measured = float(port.query("MEAS:CURR?"))
    if (enabled not in ("1", "ON", "0", "OFF") or not math.isfinite(current) or
            abs(current - round(current)) > 1e-5 or not math.isfinite(measured)):
        raise RuntimeError("Invalid Chroma readback")
    return dict(channel=channel, serial=serial, output=enabled in ("1", "ON"),
                setpoint_ma=round(current), measured_a=measured)


class FocalTrim(object):
    """Single-use read/step, with the physical owner arbitrating stop priority."""
    def __init__(self, owner, key, approved_limits=None, clock=time.monotonic):
        if type(key) is not bytes or len(key) < 32:
            raise ValueError("A dedicated focal key is required")
        self.owner, self.key, self.clock = owner, key, clock
        self.lock = threading.Lock()
        self.limits, self.tickets, self.nonces = {}, {}, {}
        for channel, pair in (approved_limits or {}).items():
            low, high = pair
            nominal = REFERENCES[channel][1]
            if (type(low) is not int or type(high) is not int or
                    not nominal - RADIUS <= low <= nominal <= high <= nominal + RADIUS):
                raise ValueError("Invalid approved limits")
            self.limits[channel] = (low, high)

    def handle(self, request, nonce):
        if not self.lock.acquire(False):
            raise RuntimeError("Acquisition busy")
        try:
            now = self.clock()
            self.nonces = {n: expiry for n, expiry in self.nonces.items() if expiry > now}
            if nonce in self.nonces or len(self.nonces) >= 128:
                raise RuntimeError("Duplicate or excessive requests")
            self.nonces[nonce] = now + 60
            if (type(request) is not dict or set(request) != {"operator","request","sent_utc"} or
                    type(request["sent_utc"]) is not int or abs(time.time()-request["sent_utc"]) > 15 or
                    not valid_hex(request["operator"], 64)):
                raise ValueError("Expired or invalid request")
            return self.execute(request["request"], request["operator"])
        finally:
            self.lock.release()

    def execute(self, data, operator):
        validate_request(data)
        channel = data["channel"]
        limits = self.limits.get(channel)
        ticket = self.tickets.pop(channel, None)
        writing = data["action"] == "step"
        if writing:
            if (not limits or not ticket or ticket[:3] != (data["ticket"], operator, data["expected_ma"])
                    or self.clock() >= ticket[3]):
                raise RuntimeError("Read again before adjusting")
            target = data["expected_ma"] + STEP * data["direction"]
            if not all(limits[0] <= x <= limits[1] for x in (target, data["expected_ma"])):
                raise RuntimeError("Outside approved limits")
        with self.owner.session(channel) as port:
            result = read_supply(port, channel)
            if writing:
                if (not result["output"] or result["setpoint_ma"] != data["expected_ma"]
                        or self.clock() >= ticket[3] or self.owner.permits_step(channel, result, target) is not True):
                    raise RuntimeError("Output, setpoint or authorization changed")
                # The only mutation is to this supply's current setpoint.
                port.write("SOUR:CURR {0:.3f}".format(target / 1000.0))
                result = read_supply(port, channel)
                if not result["output"] or result["setpoint_ma"] != target:
                    raise RuntimeError("Step not confirmed. Inspect Chroma.")
        if not writing and limits and result["output"] and limits[0] <= result["setpoint_ma"] <= limits[1]:
            token = uuid.uuid4().hex
            self.tickets[channel] = (token, operator, result["setpoint_ma"], self.clock()+15)
            result.update(ticket=token, limits_ma=limits)
        return result


def serve(handler, service, parse):
    """Called after the existing Acquisition peer check, before the NI broker."""
    nonce = handler.headers.get("X-ACQ-Nonce", "")
    try:
        sizes = handler.headers.get_all("Content-Length", [])
        if (len(sizes) != 1 or not sizes[0].isdigit() or not 0 < int(sizes[0]) <= 1024
                or handler.headers.get("Transfer-Encoding") or handler.headers.get("Content-Type") != "application/json"):
            raise ValueError()
        body = handler.rfile.read(int(sizes[0]))
        if len(body) != int(sizes[0]) or not hmac.compare_digest(
                handler.headers.get("X-ACQ-Signature", ""), signature(service.key, "request", nonce, body)):
            raise ValueError()
    except (ValueError,TypeError):
        return handler.send_error(403)
    try:
        result = service.handle(parse(body), nonce)
        status = 200
    except Exception:
        status, result = 409, {"error":"Read back at Acquisition. Do not retry an uncertain step."}
    encoded = json.dumps(result,allow_nan=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type","application/json")
    handler.send_header("Content-Length",str(len(encoded)))
    handler.send_header("Cache-Control","no-store")
    handler.send_header("X-ACQ-Response-Signature",signature(service.key,"response",nonce,encoded))
    handler.end_headers()
    handler.wfile.write(encoded)
