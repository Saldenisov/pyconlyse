"""Read Focales status on Acquisition XP through Moxa Real COM.

The optional HTTP listener exposes the same fixed read-only queries on loopback.
Run during a maintenance window with the three COM ports available.
"""
from __future__ import print_function

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import re
import time


TARGETS = (("F1", "COM12"), ("F2", "COM11"), ("F3", "COM10"))
MODEL = re.compile(r"^CHROMA[ ,]+(620\d{2}P(?:-\d+-\d+)?)(?:[ ,]|$)", re.IGNORECASE)
QUERIES = frozenset((b"*IDN?", b"CONF:OUTP?", b"SOUR:CURR?", b"MEAS:CURR?"))


def query(port, command):
    if command not in QUERIES:
        raise ValueError("Only fixed Chroma queries are allowed")
    if port.in_waiting:
        raise RuntimeError("Unexpected buffered serial data before query")
    data = command + b"\n"
    if port.write(data) != len(data):
        raise RuntimeError("Incomplete query write")
    deadline = time.monotonic() + 1.5
    response = bytearray()
    while time.monotonic() < deadline and len(response) < 256:
        chunk = port.read(1)
        if chunk == b"\n":
            return response.decode("ascii").strip()
        response.extend(chunk)
    raise RuntimeError("No complete reply to {}".format(command.decode("ascii")))


def read_number(port, command):
    value = float(query(port, command))
    if not math.isfinite(value):
        raise ValueError("Nonfinite current reply")
    return value


def read_supply(name, resource, serial_factory):
    result = dict(focale=name, port=resource, output="UNKNOWN")
    try:
        # The Windows serial driver opens a Real COM handle exclusively.
        port = serial_factory(port=None, baudrate=9600, bytesize=8, parity="N", stopbits=1,
                              timeout=.1, write_timeout=.5, xonxoff=False, rtscts=False, dsrdtr=False)
        port.dtr = False
        port.rts = False
        port.port = resource
        port.open()
        try:
            identity = query(port, b"*IDN?")
            result["identity"] = identity
            match = MODEL.match(identity)
            if not match:
                raise RuntimeError("Unrecognized Chroma 62000P identity")
            result["model"] = match.group(1)
            output = query(port, b"CONF:OUTP?").upper()
            if output not in ("ON", "OFF"):
                raise RuntimeError("Unexpected output-state reply")
            result["output"] = output
            result["setpoint_a"] = read_number(port, b"SOUR:CURR?")
            result["measured_a"] = read_number(port, b"MEAS:CURR?")
        finally:
            port.close()
    except (OSError, ValueError, RuntimeError) as error:
        result["error"] = str(error)
    return result


def read_status(serial_factory):
    rows = [read_supply(name, resource, serial_factory) for name, resource in TARGETS]
    complete = all("error" not in row for row in rows)
    return dict(observed_utc=datetime.now(timezone.utc).isoformat(),
                complete=complete,
                all_reported_off=complete and all(row["output"] == "OFF" for row in rows), supplies=rows)


class StatusHandler(BaseHTTPRequestHandler):
    timeout = 2

    def do_GET(self):
        if self.path != "/status":
            self.send_error(404)
            return
        value = read_status(self.server.serial_factory)
        data = json.dumps(value, allow_nan=False).encode("ascii")
        self.send_response(200 if value["complete"] else 503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", type=int, metavar="PORT")
    args = parser.parse_args()
    try:
        import serial
    except ImportError:
        parser.exit(2, "pySerial is required for Moxa Real COM reads.\n")
    if args.listen is None:
        value = read_status(serial.Serial)
        print(json.dumps(value, indent=2, allow_nan=False))
        return 0 if value["complete"] else 1
    server = HTTPServer(("127.0.0.1", args.listen), StatusHandler)
    server.serial_factory = serial.Serial
    try:
        print("Moxa status: http://127.0.0.1:{}/status".format(server.server_port), flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
