"""Cold restart admission for the XP LabVIEW telemetry bridge (Python 3.4)."""
import math
import time


ACK_TIMEOUT_SECONDS = 30
RESTART_COOLDOWN_SECONDS = 300


def stalled_ack_count(state):
    """Return the ACK counter to revalidate immediately before stopping."""
    delivery = state.get("telemetry_delivery", {})
    ack_count = delivery.get("everest_acknowledged")
    ack_age = delivery.get("last_ack_age_seconds")
    source_age = delivery.get("vi_age_seconds")
    if not (
        state.get("state") == "IDLE"
        and state.get("resource_count") == 0
        and state.get("native_isolation", {}).get("worker_state") == "NOT_SPAWNED"
        and state.get("recovery", {}).get("required") is False
        and state.get("cooling_safety", {}).get("active") is False
        and state.get("current_operation") is None
        and state.get("pending_operation") is None
        and state.get("shutdown_requested") is False
        and not state.get("error")
        and delivery.get("source_mode") == "LABVIEW_BRIDGE"
    ):
        return None
    pending = delivery.get("pending")
    if (type(ack_count) is int and ack_count > 0
            and type(pending) is int and pending > 0
            and type(ack_age) in (float, int) and math.isfinite(ack_age)
            and ack_age >= ACK_TIMEOUT_SECONDS
            and type(source_age) in (float, int) and 0 <= source_age < 2):
        return ack_count
    return None


class AckRestartWatchdog(object):
    def __init__(self, recovering=False, clock=None):
        self.clock = clock or time.monotonic
        self.not_before = self.clock() + (RESTART_COOLDOWN_SECONDS if recovering else 0)
        self.attempted_ack = None

    def take_request(self, state):
        if (self.clock() < self.not_before or state.get("application_view_current") is not True
                or state.get("local_request_pending")):
            return None
        count = stalled_ack_count(state)
        if count is None or count == self.attempted_ack:
            return None
        self.attempted_ack = count
        return count
