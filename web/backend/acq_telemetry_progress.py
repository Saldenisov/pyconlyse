"""Monotonic age floor for repeated reads from the fixed telemetry observer."""

from dataclasses import dataclass, field
from threading import Lock


@dataclass
class BankProgress:
    session: str
    sequence: int
    sampled_at: float
    stale: bool
    retired: set[str] = field(default_factory=set)


class TelemetryProgress:
    """One cursor per bank and bounded boot evidence for this Web process."""

    def __init__(self):
        self.banks = {}
        self.lock = Lock()

    def apply(self, publications, now, stale_after):
        with self.lock:
            for name, bank in publications.items():
                session = bank.get("session_id")
                sequence = bank.get("sequence")
                age = bank["age_seconds"]
                if session is None or sequence is None or age is None:
                    continue  # Older observers expose only the producer's own age.
                sampled_at = now - age
                cursor = self.banks.get(name)
                if cursor is None:
                    self.banks[name] = BankProgress(session, sequence, sampled_at, bank["stale"])
                    continue
                if session != cursor.session:
                    if session in cursor.retired:
                        bank.update(stale=True, freshness_reason="RETIRED_PRODUCER_SESSION")
                        continue
                    if len(cursor.retired) >= 64:
                        bank.update(stale=True, freshness_reason="WEB_PRODUCER_SESSION_LIMIT")
                        continue
                    cursor.retired.add(cursor.session)
                    cursor.session, cursor.sequence = session, -1
                if sequence < cursor.sequence:
                    bank.update(stale=True, freshness_reason="REPLAYED_PRODUCER_SEQUENCE")
                    continue
                if sequence > cursor.sequence:
                    cursor.sequence = sequence
                    cursor.sampled_at = sampled_at
                    cursor.stale = bank["stale"]
                    continue
                cursor.sampled_at = min(cursor.sampled_at, sampled_at)
                cursor.stale = cursor.stale or bank["stale"]
                bank["age_seconds"] = max(age, now - cursor.sampled_at)
                if age < stale_after <= bank["age_seconds"]:
                    bank["freshness_reason"] = "NO_PRODUCER_PROGRESS"
                bank["stale"] = cursor.stale or bank["age_seconds"] >= stale_after
