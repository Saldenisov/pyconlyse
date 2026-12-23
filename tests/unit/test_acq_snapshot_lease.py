"""Exercise the signed Acquisition read path in memory, without a listener or NI."""
import io
import json
import unittest
from types import SimpleNamespace

from legacy.xp_acq_control.elyse_agent.acquisition_control_runtime import AcquisitionControlRuntime
from legacy.xp_acq_control.elyse_agent.acquisition_http import request_signature, response_signature
from legacy.xp_acq_control.elyse_agent.acquisition_remote import _ControlHandler


class CountedResult(dict):
    copies = 0

    def __deepcopy__(self, memo):
        self.copies += 1
        return dict(self)


class SnapshotLeaseTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.runtime = AcquisitionControlRuntime(
            lambda: self.fail("unexpected backend construction"), remote_enabled=True,
            clock=lambda: self.now,
            identity=dict(runtime_protocol_version=2, session_id="a" * 32, build_id="b" * 64))
        self.broker = self.runtime.broker

    def read(self, path, authenticated=True):
        key, nonce = b"r" * 32, "c" * 32
        handler = _ControlHandler.__new__(_ControlHandler)
        handler.server = SimpleNamespace(runtime=self.runtime, key=key, allowed_peers=("127.0.0.1",))
        handler.client_address = ("127.0.0.1", 0)
        handler.command, handler.path = "GET", path
        handler.request_version = "HTTP/1.1"
        handler.requestline = "GET " + path + " HTTP/1.1"
        handler.headers = {"X-ACQ-Nonce": nonce, "X-ACQ-Signature":
                           request_signature(key, path, nonce) if authenticated else ""}
        handler.wfile = io.BytesIO()
        handler.do_GET()
        headers, body = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
        if authenticated:
            self.assertIn(b" 200 ", headers)
            self.assertIn(b"X-ACQ-Response-Signature: " + response_signature(key, nonce, body).encode("ascii"),
                          headers)
        else:
            self.assertIn(b" 401 ", headers)
        return json.loads(body.decode("utf-8"))

    def test_signed_snapshot_copies_results_once_and_issues_one_lease(self):
        result = CountedResult(command_id="d" * 32, outcome="COMPLETED")
        self.broker.records[result["command_id"]] = dict(result=result)
        control = self.read("/snapshot")["control"]
        self.assertEqual(control["results"], [result])
        self.assertEqual(result.copies, 1)
        self.assertEqual(self.broker.leases, {control["lease"]: 12.0})

    def test_status_internal_and_failed_reads_do_not_issue_leases(self):
        self.assertIsNone(self.runtime.snapshot()["control"]["lease"])
        status = self.read("/status")
        self.assertNotIn("latest", status)
        self.assertIsNone(status["control"]["lease"])
        self.assertEqual(self.read("/snapshot", authenticated=False)["error"], "authentication_required")
        self.assertFalse(self.broker.leases)

    def test_owner_exit_between_read_and_reply_reconciles_without_rewriting_body(self):
        self.runtime._state = "RUNNING"
        result = dict(command_id="e" * 32, outcome="QUEUED")
        self.broker.records[result["command_id"]] = dict(result=result)
        snapshot = self.runtime.snapshot

        def read_then_stop():
            body = snapshot()
            self.runtime._state = "STOPPED"
            self.now += 1.0
            return body

        self.runtime.snapshot = read_then_stop
        control = self.read("/snapshot")["control"]
        self.assertEqual(control["results"][0]["outcome"], "QUEUED")
        self.assertEqual(result["outcome"], "INTERRUPTED")
        self.assertEqual(self.broker.leases, {control["lease"]: 13.0})

    def test_capacity_expiry_and_disabled_control(self):
        self.broker.leases = {str(i): 12.0 for i in range(64)}
        self.assertIsNone(self.read("/snapshot")["control"]["lease"])
        self.now = 12.0
        lease = self.read("/snapshot")["control"]["lease"]
        self.assertIsNotNone(lease)
        self.assertEqual(self.broker.leases, {lease: 14.0})
        self.broker.enabled = False
        self.assertIsNone(self.read("/snapshot")["control"]["lease"])
        self.assertEqual(self.broker.leases, {lease: 14.0})
