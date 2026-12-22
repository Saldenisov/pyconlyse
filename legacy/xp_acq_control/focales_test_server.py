"""Loopback-only Acquisition rehearsal. No NI, serial or Moxa control imports.

Three virtual supplies exchange a private simulator protocol over TCP. The
instrument wire protocol and physical current are outside this rehearsal.
"""
from __future__ import print_function

import argparse
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import socket
from socketserver import StreamRequestHandler, TCPServer
from threading import Lock, Thread
import time

if __package__:
    from .elyse_agent.acquisition_procedures import execute_general_start
else:
    from elyse_agent.acquisition_procedures import execute_general_start


LOOPBACK = "127.0.0.1"
CURRENT_MA = 10
TIMEOUT_SECONDS = 2
MAX_REPLY = 512


class SupplyHandler(StreamRequestHandler):
    timeout = TIMEOUT_SECONDS

    def handle(self):
        try:
            for line in iter(lambda: self.rfile.readline(MAX_REPLY), b""):
                if not line.endswith(b"\n"):
                    return
                reply = self.server.exchange(line.rstrip(b"\r\n"))
                self.wfile.write(json.dumps(reply).encode("ascii") + b"\n")
        except OSError:
            return


class SimulatedSupply(TCPServer):
    def __init__(self, label):
        self.label = label
        self.powered = False
        self.current_ma = 0
        self.output = False
        self.lock = Lock()
        TCPServer.__init__(self, (LOOPBACK, 0), SupplyHandler)

    def set_power(self, powered):
        with self.lock:
            self.powered = powered
            if not powered:
                self.output = False
                self.current_ma = 0

    def exchange(self, command):
        with self.lock:
            if not self.powered:
                return {"error": "simulated supply is unpowered"}
            if command == b"SIM:CONFIGURE_10MA" and not self.output:
                self.current_ma = CURRENT_MA
            elif command == b"SIM:OUTPUT_ON" and self.current_ma == CURRENT_MA:
                self.output = True
            elif command == b"SIM:OUTPUT_OFF":
                self.output = False
            elif command != b"SIM:READ":
                return {"error": "unsupported simulator transition"}
            return dict(supply=self.label, output=self.output, setpoint_ma=self.current_ma,
                        measured_ma=self.current_ma if self.output else 0)

    def test_output(self):
        result = dict(supply=self.label, passed=False, output_off_verified=False)
        try:
            with socket.create_connection(self.server_address, TIMEOUT_SECONDS) as connection:
                with closing(connection.makefile("rb")) as stream:
                    def exchange(command):
                        connection.sendall(command + b"\n")
                        line = stream.readline(MAX_REPLY)
                        if not line.endswith(b"\n"):
                            raise RuntimeError("incomplete simulator reply")
                        reply = json.loads(line.decode("ascii"))
                        if not isinstance(reply, dict) or reply.get("supply") != self.label or reply.get("error"):
                            raise RuntimeError("unexpected simulator reply: " + str(reply))
                        return reply

                    try:
                        initial = exchange(b"SIM:READ")
                        if initial["output"] is not False:
                            raise RuntimeError("output was already ON")
                        if exchange(b"SIM:CONFIGURE_10MA")["setpoint_ma"] != CURRENT_MA:
                            raise RuntimeError("setpoint mismatch")
                        exchange(b"SIM:OUTPUT_ON")
                        measured = exchange(b"SIM:READ")
                        result["measured_ma"] = measured["measured_ma"]
                        if measured["output"] is not True or measured["measured_ma"] != CURRENT_MA:
                            raise RuntimeError("output or current readback mismatch")
                    except (OSError, RuntimeError, ValueError, KeyError) as exc:
                        result["error"] = str(exc)
                    finally:
                        try:
                            exchange(b"SIM:OUTPUT_OFF")
                            result["output_off_verified"] = exchange(b"SIM:READ")["output"] is False
                        except (OSError, RuntimeError, ValueError, KeyError) as exc:
                            result["cleanup_error"] = str(exc)
        except OSError as exc:
            result["error"] = str(exc)
        result["passed"] = result.get("measured_ma") == CURRENT_MA and result["output_off_verified"] and "error" not in result
        return result


class Rehearsal(object):
    def __init__(self, supplies):
        self.supplies = supplies
        self.general = False
        self.general_pulses = []
        self.last_test = None

    def start_general(self):
        if not self.general:
            self.general_pulses = []
            execute_general_start(lambda line, value: self.general_pulses.append([line, value]),
                                  lambda eps, dps: None, time.sleep, lambda: False,
                                  operator_confirmed=True)
            self.general = True

    def power_focales(self):
        if not self.general:
            raise ValueError("start General first")
        for supply in self.supplies:
            supply.set_power(True)

    def test_focales(self):
        if not self.general or not all(supply.powered for supply in self.supplies):
            raise ValueError("start General and power the virtual supplies first")
        rows = []
        try:
            for supply in self.supplies:
                row = supply.test_output()
                rows.append(row)
                if not row["output_off_verified"]:
                    break
        finally:
            for supply in self.supplies:
                supply.set_power(False)
            self.general = False
            self.last_test = dict(passed=len(rows) == len(self.supplies) and all(r["passed"] for r in rows),
                                  supplies=rows)

    def snapshot(self):
        return dict(simulated=True, hardware_writes=False, general=self.general,
                    general_pulses=self.general_pulses, last_test=self.last_test,
                    supplies=[dict(supply=s.label, powered=s.powered, output=s.output) for s in self.supplies])


class RehearsalHandler(BaseHTTPRequestHandler):
    timeout = TIMEOUT_SECONDS
    operations = {"/general": "start_general", "/focales/power": "power_focales",
                  "/focales/test": "test_focales"}

    def respond(self, status, value):
        body = json.dumps(value).encode("ascii")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/status":
            self.respond(200, self.server.rehearsal.snapshot())
        else:
            self.respond(404, {"error": "unknown path"})

    def do_POST(self):
        operation = self.operations.get(self.path)
        if operation is None:
            self.respond(404, {"error": "unknown operation"})
            return
        if self.headers.get("Content-Length") not in (None, "0") or self.headers.get("Transfer-Encoding"):
            self.respond(400, {"error": "operation does not take arguments"})
            return
        try:
            getattr(self.server.rehearsal, operation)()
        except ValueError as exc:
            self.respond(409, {"error": str(exc)})
            return
        state = self.server.rehearsal.snapshot()
        status = 502 if operation == "test_focales" and not state["last_test"]["passed"] else 200
        self.respond(status, state)


@contextmanager
def open_rehearsal(port):
    supplies, workers = [], []
    try:
        for label in ("F1", "F2", "F3"):
            supply = SimulatedSupply(label)
            supplies.append(supply)
            worker = Thread(target=supply.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            worker.start()
            workers.append(worker)
        server = HTTPServer((LOOPBACK, port), RehearsalHandler)
        try:
            server.rehearsal = Rehearsal(supplies)
            yield server
        finally:
            server.server_close()
    finally:
        for supply, worker in zip(supplies, workers):
            supply.shutdown()
            worker.join()
        for supply in supplies:
            supply.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8876)
    args = parser.parse_args()
    try:
        with open_rehearsal(args.port) as server:
            print("SIMULATION http://127.0.0.1:{}/status".format(server.server_port), flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
