"""Python 3.4 offline checks. Run with the patched XP package on sys.path."""
import json
import threading
import unittest
from unittest.mock import Mock, patch

from elyse_agent import dual_mode_telemetry as dual
from elyse_agent import standard_banks as banks
from elyse_agent.errors import CommandError
from elyse_agent.telemetry_publisher import StandardTelemetryPublisher


ADDRESS = ("127.0.0.1", 1)
KEY = b"offline-synthetic-telemetry-fixture-0000"


def xml(value):
    rows = []
    for name in banks.BANKS:
        rows.append(
            "<Cluster><Name/><NumElts>3</NumElts>"
            "<String><Name/><Val>{0}</Val></String>"
            "<LvVariant><Name/><DBL><Name/><Val>{1}</Val></DBL></LvVariant>"
            "<Cluster><Name/><NumElts>3</NumElts>"
            "<Boolean><Name/><Val>0</Val></Boolean><I32><Name/><Val>0</Val></I32>"
            "<String><Name/><Val/></String></Cluster></Cluster>".format(name, value))
    return ("<LvVariant><Name/><Array><Name/><Dimsize>27</Dimsize>"
            + "".join(rows) + "</Array></LvVariant>").encode("ascii")


class Runtime(object):
    def __init__(self):
        self._lock = threading.RLock()
        self.now = 10.0
        self.busy = False
        self.value = dict(session_id="a" * 32, state="IDLE", state_revision=0,
                          sequence=0, stale=True, error="", latest=None,
                          telemetry_bridge_mode=True, telemetry_view_current=True)

    def _clock(self):
        return self.now

    def try_telemetry_snapshot(self):
        return None if self.busy else self.value


class TelemetryChecks(unittest.TestCase):
    def setUp(self):
        self.runtime = Runtime()
        self.pub = dual.DualModeTelemetryPublisher(
            self.runtime, ADDRESS, KEY, clock=self.runtime._clock)
        self.pub.outbox._clock = self.runtime._clock

    def test_native_single_encoding_and_source_age(self):
        sample = dict(kind="analog_input", device=1, legacy_scaled_values=[3.5] * 64)
        self.runtime.value.update(
            state="RUNNING", stale=False, telemetry_bridge_mode=False, age_seconds=0.25,
            latest=dict(source="python_daqmx_acquisition", simulated=False,
                        banks={"C1_NI6071E_AI": sample}))
        for pub in (self.pub, StandardTelemetryPublisher(self.runtime, ADDRESS, KEY)):
            with patch.object(json, "dumps", wraps=json.dumps) as encode:
                self.assertTrue(pub.publish_once())
                self.assertFalse(pub.publish_once())
                self.assertEqual(encode.call_count, 1)
            head = pub.outbox.peek()
            self.assertGreaterEqual(head["age_seconds_on_xp"], 0.25)
            self.assertEqual(head["packet"]["data"]["banks"][0]["data"], [3.5] * 64)
            banks.validate_standard_packet(head["packet"])
        with self.assertRaises(CommandError):
            banks.standard_packet(self.runtime.value, -1)

    def test_warm_bridge_keeps_inflight_head_and_validates_replacement(self):
        self.pub.ingest(xml(1), ADDRESS[0])
        box = self.pub.outbox
        head = box.peek()
        self.runtime.now += 1
        with patch.object(banks, "_record", side_effect=AssertionError("unused bank")):
            with patch.object(json, "dumps", wraps=json.dumps) as encode:
                self.assertEqual(self.pub.ingest(xml(2), ADDRESS[0])["sequence"], 2)
                self.assertEqual(encode.call_count, 1)
        self.assertFalse(self.pub.publish_once())
        with self.assertRaises(ValueError):
            box.acknowledge(head["relay_id"], head["message_id"] + 1)
        self.assertEqual(box.peek()["packet"], head["packet"])
        self.assertEqual(box.peek()["age_seconds_on_xp"], 1)
        box.acknowledge(head["relay_id"], head["message_id"])
        self.assertEqual(box.peek()["packet"]["data"]["banks"], dual.decode_snapshot_xml(xml(2)))
        self.runtime.now += 1
        bad = dual.decode_snapshot_xml(xml(3))[::-1]
        with patch.object(dual, "decode_snapshot_xml", return_value=bad):
            with self.assertRaises(ValueError):
                self.pub.ingest(xml(3), ADDRESS[0])
        self.assertEqual(self.pub.sequence, 2)
        self.assertEqual(self.pub.last_vi_receipt, 11)
        self.assertEqual(box.status()["pending"], 1)

    def test_busy_owner_denies_ingress_without_waiting(self):
        self.runtime._lock = Mock()
        self.runtime._lock.acquire.return_value = False
        with self.assertRaisesRegex(ValueError, "OWNER_STATE_BUSY"):
            self.pub.ingest(xml(1), ADDRESS[0])
        self.runtime._lock.acquire.assert_called_once_with(False)
        self.assertIsNone(self.pub.last_vi_receipt)
        self.assertIsNone(self.pub.outbox.peek())
        with self.assertRaises(RuntimeError):
            self.pub.assert_initialize_allowed()

    def test_busy_poll_preserves_image_until_quiet_interval(self):
        self.pub.ingest(xml(1), ADDRESS[0])
        self.runtime.busy = True
        self.runtime.now += 1
        self.assertFalse(self.pub.publish_once())
        self.assertEqual(self.pub.sequence, 1)
        self.runtime.now += 1
        self.pub.assert_initialize_allowed()
        with patch.object(json, "dumps", wraps=json.dumps) as encode:
            self.assertTrue(self.pub.publish_once())
            self.assertEqual(encode.call_count, 1)
        packet = self.pub.outbox.peek()["packet"]
        self.assertEqual(packet["sequence"], 2)
        self.assertTrue(all(row["data"] is None and row["error"]["source"] == "OWNER_STATE_BUSY"
                            for row in packet["data"]["banks"]))

    def test_failed_boundary_does_not_change_last_accepted_mode_or_receipt(self):
        for state, bridge, prior_mode in (("IDLE", True, "PYTHON_NATIVE"),
                                          ("FAULT", False, "LABVIEW_BRIDGE")):
            self.runtime.value.update(state=state, telemetry_bridge_mode=bridge)
            self.pub.mode = prior_mode
            self.pub.last_vi_receipt = 8.5
            self.pub.owner_state_current = False
            with patch.object(self.pub.outbox, "enqueue", side_effect=ValueError("rejected")):
                with self.assertRaisesRegex(ValueError, "rejected"):
                    self.pub.publish_once()
            self.assertEqual(self.pub.mode, prior_mode)
            self.assertEqual(self.pub.last_vi_receipt, 8.5)
            self.assertFalse(self.pub.owner_state_current)
            self.assertEqual(self.pub.sequence, 0)
            self.assertIsNone(self.pub.identity)

    def test_poll_cannot_overwrite_concurrently_admitted_vi(self):
        capture = self.pub.view.snapshot

        def delayed():
            old = capture().copy()
            with patch.object(self.pub.view, "snapshot", capture):
                self.pub.ingest(xml(5), ADDRESS[0])
            old.update(state="RUNNING", telemetry_bridge_mode=False)
            return old

        with patch.object(self.pub.view, "snapshot", delayed):
            self.assertFalse(self.pub.publish_once())
        self.assertEqual(self.pub.sequence, 1)
        self.assertEqual(self.pub.outbox.peek()["packet"]["source_site"], dual.BRIDGE_SITE)


if __name__ == "__main__":
    unittest.main()
