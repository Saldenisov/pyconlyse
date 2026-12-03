import json
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from legacy.xp_acq_control.focales_test_server import SimulatedSupply, open_rehearsal


class FocalesTestServerTests(unittest.TestCase):
    def setUp(self):
        context = open_rehearsal(0)
        self.server = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        worker = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method="POST"):
        url = "http://127.0.0.1:{}{}".format(self.server.server_port, path)
        try:
            reply = urlopen(Request(url, method=method), timeout=12)
        except HTTPError as exc:
            reply = exc
        with reply:
            return reply.code, json.loads(reply.read().decode("ascii"))

    def power(self):
        self.assertEqual(self.request("/general")[0], 200)
        status, state = self.request("/focales/power")
        self.assertEqual(status, 200)
        self.assertTrue(all(s["powered"] and not s["output"] for s in state["supplies"]))

    def test_three_tcp_measurements_and_off_after_each(self):
        self.assertEqual(self.request("/focales/power")[0], 409)
        self.assertEqual(self.request("/focales/test")[0], 409)
        self.power()
        status, state = self.request("/focales/test")
        self.assertEqual(status, 200)
        self.assertTrue(state["simulated"])
        self.assertFalse(state["hardware_writes"])
        self.assertTrue(state["last_test"]["passed"])
        self.assertEqual([(s["supply"], s["measured_ma"], s["output_off_verified"])
                          for s in state["last_test"]["supplies"]],
                         [("F1", 10, True), ("F2", 10, True), ("F3", 10, True)])
        self.assertFalse(state["general"])
        self.assertTrue(all(not s["powered"] and not s["output"] for s in state["supplies"]))

    def test_unconfirmed_off_aborts_and_resets_the_rehearsal(self):
        self.power()
        original = SimulatedSupply.exchange

        def ignore_off(supply, command):
            if supply.label == "F1" and command == b"SIM:OUTPUT_OFF":
                command = b"SIM:READ"
            return original(supply, command)

        with patch.object(SimulatedSupply, "exchange", ignore_off):
            status, state = self.request("/focales/test")
        self.assertEqual(status, 502)
        self.assertFalse(state["last_test"]["passed"])
        self.assertEqual(len(state["last_test"]["supplies"]), 1)
        self.assertFalse(state["last_test"]["supplies"][0]["output_off_verified"])
        self.assertTrue(all(not s["powered"] and not s["output"] for s in state["supplies"]))


if __name__ == "__main__":
    unittest.main()
