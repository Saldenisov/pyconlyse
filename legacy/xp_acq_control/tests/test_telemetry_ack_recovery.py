import copy
import unittest

from elyse_agent.telemetry_ack_recovery import AckRestartWatchdog, stalled_ack_count


def stalled_bridge():
    return dict(
        state="IDLE", resource_count=0, native_isolation=dict(worker_state="NOT_SPAWNED"),
        recovery=dict(required=False), cooling_safety=dict(active=False), current_operation=None,
        pending_operation=None, shutdown_requested=False, error="", application_view_current=True,
        local_request_pending=False,
        telemetry_delivery=dict(source_mode="LABVIEW_BRIDGE", everest_acknowledged=18,
                                last_ack_age_seconds=31, pending=2, vi_age_seconds=.2),
    )


class TelemetryAckRecoveryTest(unittest.TestCase):
    def test_only_one_request_while_ack_has_not_advanced(self):
        state = stalled_bridge()
        watchdog = AckRestartWatchdog(clock=lambda: 0)
        self.assertEqual(watchdog.take_request(state), 18)
        self.assertIsNone(watchdog.take_request(state))
        state["telemetry_delivery"]["everest_acknowledged"] = 19
        self.assertEqual(watchdog.take_request(state), 19)

    def test_does_not_restart_without_a_current_source_and_pending_work(self):
        for field, value in (("vi_age_seconds", 3), ("pending", 0), ("last_ack_age_seconds", 29),
                             ("last_ack_age_seconds", None), ("everest_acknowledged", 0)):
            state = stalled_bridge()
            state["telemetry_delivery"][field] = value
            self.assertIsNone(stalled_ack_count(state), field)

    def test_blocks_native_owner_recovery_and_pending_operations(self):
        baseline = stalled_bridge()
        cases = dict(state="RUNNING", resource_count=1, native_isolation=dict(worker_state="RUNNING"),
                     recovery=dict(required=True), cooling_safety=dict(active=True),
                     current_operation="initialize", pending_operation="initialize", shutdown_requested=True)
        for field, value in cases.items():
            state = copy.deepcopy(baseline)
            state[field] = value
            self.assertIsNone(stalled_ack_count(state), field)

    def test_waits_after_automatic_restart_and_rejects_stale_ui(self):
        now = [0]
        watchdog = AckRestartWatchdog(recovering=True, clock=lambda: now[0])
        state = stalled_bridge()
        self.assertIsNone(watchdog.take_request(state))
        now[0] = 300
        self.assertIsNone(watchdog.take_request(dict(state, application_view_current=False)))
        self.assertIsNone(watchdog.take_request(dict(state, local_request_pending=True)))
        self.assertEqual(watchdog.take_request(state), 18)


if __name__ == "__main__":
    unittest.main()
