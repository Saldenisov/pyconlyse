"""In-memory buffer and frame selection for read-only Acquisition telemetry."""

from collections import deque
from datetime import datetime, timezone
import json
import threading
import time

from legacy.xp_acq_control.elyse_agent.shared_state import BANKS


CAPACITY = 600
MAX_FRAME_BYTES = 128 * 1024
MAX_AGE_SECONDS = 2.0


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
