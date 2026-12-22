"""Local, on-demand Chroma diagnostics over the XP NI-VISA Real COM ports.

Run on Acquisition XP with 32-bit Python 3.4 and the existing NI-VISA driver.
The server listens on 127.0.0.1. GET / reports the routes without opening VISA.
POST /focales/1/identify or /focales/1/readback takes an empty body and the
X-Chroma-Probe-Token printed at startup. Focales 2 and 3 use the same routes.
Use a powered unit and a quiescent production Chroma path. Each request locks
one COM resource and closes it before returning. No background polling.
--test-focale 1 permits POST /focales/1/setpoints with a JSON object such as
{"current_a": 0.01}. Add "voltage_v" only to test that setpoint too. Writes
require OUTPUT OFF and are verified in the same session. There is no
output-enable or instrument-state recall.
"""

import argparse
import binascii
import ctypes
from decimal import Decimal
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import os
import re
import time


RESOURCES = {1: "COM12", 2: "COM11", 3: "COM10"}
TIMEOUT_MS = 1500
REPLY_LIMIT = 256
# Attribute IDs and enum values from the NI-VISA C header (visa.h).
SERIAL_ATTRIBUTES = (
    (0x3FFF001A, TIMEOUT_MS),  # VI_ATTR_TMO_VALUE
    (0x3FFF0021, 9600),        # VI_ATTR_ASRL_BAUD
    (0x3FFF0022, 8),           # VI_ATTR_ASRL_DATA_BITS
    (0x3FFF0023, 0),           # VI_ASRL_PAR_NONE
    (0x3FFF0024, 10),          # VI_ASRL_STOP_ONE
    (0x3FFF0025, 0),           # VI_ASRL_FLOW_NONE
    (0x3FFF0018, 10),          # VI_ATTR_TERMCHAR: LF
    (0x3FFF00B3, 2),           # VI_ATTR_ASRL_END_IN: VI_ASRL_END_TERMCHAR
    (0x3FFF00B4, 0),           # VI_ATTR_ASRL_END_OUT: VI_ASRL_END_NONE
)
# Wire queries verified in the saved chr62000.dll, including the LF terminator.
IDENTITY_QUERY = b"*IDN?\n"
OUTPUT_QUERY = b"CONF:OUTP?\n"
ERROR_QUERY = b":SYST:ERR?\n"
READBACK_QUERIES = (
    ("output_enabled", OUTPUT_QUERY),
    ("voltage_setpoint_v", b"SOUR:VOLT?\n"),
    ("current_setpoint_a", b"SOUR:CURR?\n"),
)
TEST_MAX = Decimal("0.10")
TEST_STEP = Decimal("0.01")
MAX_REQUEST_BYTES = 256


class VisaError(Exception):
    def __init__(self, phase, status):
        self.phase = phase
        self.status = status
        Exception.__init__(self, "{0}: {1} (0x{2:08X})".format(
            phase, status, status & 0xffffffff))


def check_visa(phase, status):
    if status < 0:
        raise VisaError(phase, status)


class Visa:
    def __init__(self):
        if os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 4:
            raise RuntimeError("Run with 32-bit Windows Python and NI-VISA")
        self.dll = ctypes.WinDLL(os.path.join(os.environ["SystemRoot"], "System32", "visa32.dll"))
        uint = ctypes.c_uint32
        p_uint = ctypes.POINTER(uint)
        for name, parameters in (
                ("viOpenDefaultRM", [p_uint]),
                ("viOpen", [uint, ctypes.c_char_p, uint, uint, p_uint]),
                ("viSetAttribute", [uint, uint, uint]),
                ("viWrite", [uint, ctypes.c_char_p, uint, p_uint]),
                ("viRead", [uint, ctypes.c_void_p, uint, p_uint]),
                ("viClose", [uint])):
            function = getattr(self.dll, name)
            function.argtypes = parameters
            function.restype = ctypes.c_int32

    def write(self, session, command):
        count = ctypes.c_uint32()
        name = command.rstrip().decode("ascii")
        check_visa("viWrite " + name, self.dll.viWrite(session, command, len(command), ctypes.byref(count)))
        if count.value != len(command):
            raise RuntimeError("Short serial write for " + name)

    def query(self, session, command):
        self.write(session, command)
        name = command.rstrip().decode("ascii")
        count = ctypes.c_uint32()
        buffer = ctypes.create_string_buffer(REPLY_LIMIT)
        check_visa("viRead " + name, self.dll.viRead(session, buffer, len(buffer), ctypes.byref(count)))
        raw = buffer.raw[:count.value]
        if not raw.endswith(b"\n"):
            raise RuntimeError("Incomplete serial reply for " + name)
        reply = raw.rstrip(b"\r\n").decode("ascii")
        if not reply or not all(" " <= char <= "~" for char in reply):
            raise RuntimeError("Invalid serial reply for " + name)
        return reply.strip()

    def probe(self, focale, readback):
        return self._with_session(focale, lambda query, write: read_unit(query, readback))

    def setpoints(self, focale, values):
        validate_test_setpoints(values)
        return self._with_session(focale, lambda query, write: set_unit(query, write, values))

    def _with_session(self, focale, operation):
        resource = RESOURCES[focale]
        manager, session = ctypes.c_uint32(), ctypes.c_uint32()
        check_visa("viOpenDefaultRM", self.dll.viOpenDefaultRM(ctypes.byref(manager)))
        try:
            check_visa("viOpen " + resource, self.dll.viOpen(
                manager, resource.encode("ascii"), 1, TIMEOUT_MS, ctypes.byref(session)))
            try:
                for attribute, value in SERIAL_ATTRIBUTES:
                    check_visa("viSetAttribute 0x{0:08X}".format(attribute),
                               self.dll.viSetAttribute(session, attribute, value))
                return operation(lambda command: self.query(session, command),
                                 lambda command: self.write(session, command))
            finally:
                check_visa("viClose " + resource, self.dll.viClose(session))
        finally:
            check_visa("viClose resource manager", self.dll.viClose(manager))


def read_identity(query):
    identity = query(IDENTITY_QUERY)
    if not identity.upper().startswith("CHROMA"):
        raise RuntimeError("Unexpected instrument identity: " + identity)
    return identity


def read_value(query, name, command):
    value = query(command)
    if name == "output_enabled":
        states = {"ON": True, "OFF": False, "1": True, "0": False}
        if value.upper() not in states:
            raise RuntimeError("Unrecognized output-state reply: " + value)
        return states[value.upper()]
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise RuntimeError("Invalid setpoint readback: " + value)
    return number


def read_unit(query, readback):
    result = {"identity": read_identity(query)}
    if readback:
        for name, command in READBACK_QUERIES:
            result[name] = read_value(query, name, command)
    return result


def validate_test_setpoints(values):
    if type(values) is not dict or set(values) not in ({"current_a"}, {"voltage_v", "current_a"}):
        raise ValueError("Exactly current_a and optional voltage_v are accepted")
    for value in values.values():
        if (type(value) is not Decimal or not value.is_finite()
                or not 0 <= value <= TEST_MAX or value != value.quantize(TEST_STEP)):
            raise ValueError("Use numeric values from 0.00 to 0.10 in steps of 0.01")


def parse_test_setpoints(raw):
    def unique_fields(items):
        fields = dict(items)
        if len(fields) != len(items):
            raise ValueError("Duplicate JSON field")
        return fields

    values = json.loads(raw.decode("utf-8"), parse_float=Decimal, parse_int=Decimal,
                        object_pairs_hook=unique_fields)
    validate_test_setpoints(values)
    return values


def require_output_off(query):
    if read_value(query, "output_enabled", OUTPUT_QUERY):
        raise RuntimeError("OUTPUT is ON; setpoint test stopped")


def require_no_error(query):
    reply = query(ERROR_QUERY)
    code = re.match(r"^([+-]?\d+)\s*(?:,|$)", reply)
    if code is None or int(code.group(1)) != 0:
        raise RuntimeError("Chroma error queue: " + reply)


def set_unit(query, write, values):
    result = {"identity": read_identity(query)}
    require_output_off(query)
    require_no_error(query)
    for field, name, source in (("current_a", "current_setpoint_a", "SOUR:CURR"),
                                ("voltage_v", "voltage_setpoint_v", "SOUR:VOLT")):
        if field not in values:
            continue
        target = values[field].copy_abs()
        write("{0} {1:.2f}\n".format(source, target).encode("ascii"))
        if query(b"*OPC?\n") not in ("1", "+1"):
            raise RuntimeError("Chroma did not confirm completion for " + source)
        require_no_error(query)
        actual = read_value(query, name, (source + "?\n").encode("ascii"))
        require_output_off(query)
        if actual != float(target):
            raise RuntimeError("Setpoint readback differs for {0}: {1}".format(source, actual))
        result[name] = actual
    result["output_enabled"] = False
    return result


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(2.0)
        BaseHTTPRequestHandler.setup(self)

    def reply(self, status, value):
        raw = json.dumps(value, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/":
            test_focale = getattr(self.server, "test_focale", None)
            mode = "OUTPUT_OFF_SETPOINT_TEST" if test_focale is not None else "READ_ONLY_REAL_COM"
            self.reply(200, dict(mode=mode, focale_resources=RESOURCES, test_focale=test_focale))
        else:
            self.reply(404, dict(error="UNKNOWN_ROUTE"))

    def do_POST(self):
        route = re.fullmatch(r"/focales/([123])/(identify|readback|setpoints)", self.path)
        if route is None:
            self.reply(404, dict(error="UNKNOWN_ROUTE"))
            return
        token = self.headers.get("X-Chroma-Probe-Token", "").encode("utf-8")
        if not hmac.compare_digest(token, self.server.token):
            self.reply(403, dict(error="TOKEN_REQUIRED"))
            return
        focale = int(route.group(1))
        action = route.group(2)
        length = self.headers.get("Content-Length", "0")
        if self.headers.get("Transfer-Encoding"):
            self.reply(400, dict(error="TRANSFER_ENCODING_UNSUPPORTED"))
            return
        values = None
        if action == "setpoints":
            if focale != getattr(self.server, "test_focale", None):
                self.reply(403, dict(error="SETPOINT_TEST_NOT_ENABLED_FOR_THIS_FOCALE"))
                return
            if not re.fullmatch(r"[1-9][0-9]{0,2}", length) or int(length) > MAX_REQUEST_BYTES:
                self.reply(400, dict(error="BOUNDED_JSON_BODY_REQUIRED"))
                return
            try:
                raw = self.rfile.read(int(length))
                if len(raw) != int(length):
                    raise ValueError("Incomplete request body")
                values = parse_test_setpoints(raw)
            except (OSError, ValueError, ArithmeticError) as error:
                self.reply(400, dict(error=str(error)))
                return
        elif length != "0":
            self.reply(400, dict(error="EMPTY_BODY_REQUIRED"))
            return
        started = time.monotonic()
        result = dict(focale=focale, resource=RESOURCES[focale])
        try:
            if action == "setpoints":
                result.update(self.server.setpoints(focale, values))
            else:
                result.update(self.server.probe(focale, action == "readback"))
            status = 200
        except VisaError as error:
            result.update(error=str(error), phase=error.phase, visa_status=error.status)
            status = 502
        except (OSError, ValueError, RuntimeError) as error:
            result["error"] = str(error)
            status = 502
        if status != 200 and action == "setpoints":
            result["verification_required"] = True
        result["elapsed_ms"] = round(1000 * (time.monotonic() - started))
        self.reply(status, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8781)
    parser.add_argument("--test-focale", type=int, choices=sorted(RESOURCES),
                        help="Permit low test setpoints for one Focale while OUTPUT is OFF")
    args = parser.parse_args()
    server = HTTPServer(("127.0.0.1", args.port), Handler)
    server.token = binascii.hexlify(os.urandom(16))
    server.test_focale = args.test_focale
    server.probe = lambda focale, readback: Visa().probe(focale, readback)
    server.setpoints = lambda focale, values: Visa().setpoints(focale, values)
    try:
        print("Chroma diagnostics: http://127.0.0.1:{0}/".format(server.server_port), flush=True)
        print("X-Chroma-Probe-Token: " + server.token.decode("ascii"), flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
