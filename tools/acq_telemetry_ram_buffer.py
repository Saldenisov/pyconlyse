"""Temporary read-only Acquisition telemetry buffer on Everest."""

from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

from legacy.xp_acq_control.elyse_agent.shared_state import BANKS


DEVICE = "tango://10.20.30.202:10000/elyse/acquisition/telemetry"
PORT = 8784
CAPACITY = 600
MAX_FRAME_BYTES = 128 * 1024
MAX_AGE_SECONDS = 2.0
POLL_SECONDS = 0.5


def fresh(age):
    return type(age) in (int, float) and 0 <= age < MAX_AGE_SECONDS


def select_frame(telemetry, view):
    """Prefer a current complete standard snapshot, else keep native NI inputs."""
    banks = telemetry.get("publications") or {}
    if set(banks) == set(BANKS):
        identities = {
            (bank.get("session_id"), bank.get("sequence"), bank.get("relay_id"))
            for bank in banks.values()
        }
        if len(identities) == 1 and all(
            bank.get("stale") is False and fresh(bank.get("age_seconds"))
            for bank in banks.values()
        ):
            session, sequence, relay = identities.pop()
            return dict(source="standard_telemetry", session_id=session,
                        sequence=sequence, relay_id=relay, banks={
                            name: {field: bank.get(field) for field in ("data", "error")}
                            for name, bank in banks.items()
                        })

    runtime = view.get("runtime") or {}
    latest = runtime.get("latest") or {}
    if (view.get("quality") == "FRESH" and not view.get("bridge_error")
            and fresh(view.get("bridge_age_seconds")) and runtime.get("state") == "RUNNING"
            and runtime.get("measurement_current") is True and runtime.get("stale") is False
            and fresh(runtime.get("age_seconds")) and latest.get("simulated") is False
            and latest.get("source") == "python_daqmx_acquisition" and latest.get("banks")):
        return dict(source="python_native_inputs", session_id=runtime.get("session_id"),
                    sequence=runtime.get("sequence"), sampled_utc=latest.get("received_utc"),
                    banks=latest["banks"])
    return None


class RamBuffer:
    def __init__(self, capacity=CAPACITY):
        self.frames = deque(maxlen=capacity)
        self.lock = threading.Lock()
        self.last_identity = {}
        self.last_frame = None
        self.last_at = None
        self.total = 0
        self.error = "Waiting for current telemetry"

    def append(self, frame):
        source = frame["source"]
        session, sequence = frame["session_id"], frame["sequence"]
        if not session or type(sequence) is not int or sequence < 0:
            raise ValueError("Missing source sequence identity")
        epoch = (session, frame.get("relay_id"))
        with self.lock:
            previous = self.last_identity.get(source)
            if previous and previous[0] == epoch and sequence <= previous[1]:
                return
            frame = dict(frame, observed_utc=datetime.now(timezone.utc).isoformat())
            encoded = json.dumps(frame, allow_nan=False, separators=(",", ":")).encode()
            if len(encoded) > MAX_FRAME_BYTES:
                raise ValueError("Snapshot exceeds RAM buffer frame limit")
            self.frames.append(encoded)
            self.last_identity[source] = (epoch, sequence)
            self.last_frame = dict(source=source, sequence=sequence, bank_count=len(frame["banks"]),
                                   observed_utc=frame["observed_utc"])
            self.last_at = time.monotonic()
            self.total += 1
            self.error = ""

    def set_error(self, error):
        with self.lock:
            self.error = error

    def status(self):
        with self.lock:
            age = None if self.last_at is None else time.monotonic() - self.last_at
            return dict(storage="volatile_ram", capacity=self.frames.maxlen, retained=len(self.frames),
                        total=self.total, evicted=self.total - len(self.frames),
                        fresh=fresh(age) and not self.error, last_age_seconds=age,
                        last=self.last_frame, error=self.error)

    def recent(self, limit):
        with self.lock:
            frames = list(self.frames)[-limit:]
        return b"[" + b",".join(frames) + b"]"


def collect(buffer, stop):
    import tango

    proxy = tango.DeviceProxy(DEVICE)
    proxy.set_timeout_millis(1200)
    while not stop.is_set():
        try:
            telemetry, view = (json.loads(a.value) for a in
                               proxy.read_attributes(["telemetry_json", "runtime_json"]))
            frame = select_frame(telemetry, view)
            if frame is None:
                buffer.set_error("No current Acquisition snapshot")
            else:
                buffer.append(frame)
        except (tango.DevFailed, ValueError, TypeError, KeyError) as error:
            buffer.set_error(type(error).__name__)
        stop.wait(POLL_SECONDS)


class ReadOnlyHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(2)

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{PORT}":
            self.send_error(403)
            return
        request = urlsplit(self.path)
        if request.path == "/status":
            body = json.dumps(self.server.buffer.status(), allow_nan=False).encode()
        elif request.path == "/frames":
            try:
                limit, = parse_qs(request.query).get("limit", ["20"])
                limit = int(limit)
                if not 1 <= limit <= CAPACITY:
                    raise ValueError
            except ValueError:
                self.send_error(400)
                return
            body = self.server.buffer.recent(limit)
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    buffer = RamBuffer()
    stop = threading.Event()
    with HTTPServer(("127.0.0.1", PORT), ReadOnlyHandler) as server:
        server.buffer = buffer
        worker = threading.Thread(target=collect, args=(buffer, stop), daemon=True)
        worker.start()
        try:
            server.serve_forever()
        finally:
            stop.set()
            worker.join(timeout=2)


if __name__ == "__main__":
    main()
