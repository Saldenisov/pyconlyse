import ctypes
from decimal import Decimal
from http.client import HTTPConnection
from http.server import HTTPServer
import json
import threading
import unittest

from tools.chroma_readonly_server import Handler, Visa, VisaError, parse_test_setpoints


ZERO_SETPOINTS = dict(voltage_v=Decimal(0), current_a=Decimal(0))


class FakeVisaLibrary:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.writes = []
        self.closed = []
        self.opened = []

    def viOpenDefaultRM(self, result):
        result._obj.value = 41
        return 0

    def viOpen(self, manager, resource, mode, timeout, result):
        self.opened.append((manager.value, resource, mode, timeout))
        result._obj.value = 42
        return 0

    def viSetAttribute(self, session, attribute, value):
        return 0

    def viWrite(self, session, data, size, count):
        self.writes.append(data)
        count._obj.value = size
        return 0

    def viRead(self, session, buffer, size, count):
        reply = next(self.replies)
        if isinstance(reply, int):
            return reply
        ctypes.memmove(buffer, reply, len(reply))
        count._obj.value = len(reply)
        return 0

    def viClose(self, handle):
        self.closed.append(handle.value)
        return 0


class VisaTests(unittest.TestCase):
    def fixture(self, replies):
        visa = Visa.__new__(Visa)
        visa.dll = FakeVisaLibrary(replies)
        return visa

    def test_readback_queries_and_closes_exclusive_port(self):
        visa = self.fixture([b"CHROMA 62000,1.0\r\n", b"OFF\n", b"0.10\n", b"0.01\n"])
        result = visa.probe(1, True)
        self.assertEqual(result, dict(identity="CHROMA 62000,1.0", output_enabled=False,
                                      voltage_setpoint_v=.10, current_setpoint_a=.01))
        self.assertEqual(visa.dll.opened, [(41, b"COM12", 1, 1500)])
        self.assertEqual(visa.dll.writes,
                         [b"*IDN?\n", b"CONF:OUTP?\n", b"SOUR:VOLT?\n", b"SOUR:CURR?\n"])
        self.assertEqual(visa.dll.closed, [42, 41])

    def test_timeout_does_not_send_followup_queries(self):
        visa = self.fixture([-1073807339])
        with self.assertRaises(VisaError) as caught:
            visa.probe(3, True)
        self.assertEqual(caught.exception.status, -1073807339)
        self.assertEqual(caught.exception.phase, "viRead *IDN?")
        self.assertEqual(visa.dll.opened, [(41, b"COM10", 1, 1500)])
        self.assertEqual(visa.dll.writes, [b"*IDN?\n"])
        self.assertEqual(visa.dll.closed, [42, 41])

    def test_unidentified_device_does_not_receive_readback_queries(self):
        visa = self.fixture([b"OTHER,MODEL\n"])
        with self.assertRaisesRegex(RuntimeError, "Unexpected instrument identity"):
            visa.probe(2, True)
        self.assertEqual(visa.dll.writes, [b"*IDN?\n"])
        self.assertEqual(visa.dll.closed, [42, 41])

    def test_zero_setpoints_are_written_and_read_back_with_output_off(self):
        visa = self.fixture([b"CHROMA 62000P\n", b"OFF\n", b'0,"No error"\n',
                             b"1\n", b"0\n", b"0.00\n", b"0\n",
                             b"+1\n", b"0\n", b"0.00\n", b"OFF\n"])
        result = visa.setpoints(2, ZERO_SETPOINTS)
        self.assertEqual(result, dict(identity="CHROMA 62000P", output_enabled=False,
                                      voltage_setpoint_v=0., current_setpoint_a=0.))
        self.assertEqual(visa.dll.writes, [
            b"*IDN?\n", b"CONF:OUTP?\n", b":SYST:ERR?\n",
            b"SOUR:CURR 0.00\n", b"*OPC?\n", b":SYST:ERR?\n",
            b"SOUR:CURR?\n", b"CONF:OUTP?\n",
            b"SOUR:VOLT 0.00\n", b"*OPC?\n", b":SYST:ERR?\n",
            b"SOUR:VOLT?\n", b"CONF:OUTP?\n",
        ])
        self.assertEqual(visa.dll.closed, [42, 41])

    def test_output_on_blocks_writes(self):
        visa = self.fixture([b"CHROMA 62000P\n", b"ON\n"])
        with self.assertRaisesRegex(RuntimeError, "OUTPUT is ON"):
            visa.setpoints(1, ZERO_SETPOINTS)
        self.assertEqual(visa.dll.writes, [b"*IDN?\n", b"CONF:OUTP?\n"])
        self.assertEqual(visa.dll.closed, [42, 41])

    def test_current_only_writes_one_hundredth_amp_without_voltage_or_output_write(self):
        visa = self.fixture([b"CHROMA 62000P\n", b"OFF\n", b"0\n",
                             b"1\n", b"0\n", b"0.01\n", b"OFF\n"])
        values = parse_test_setpoints(b'{"current_a":0.01}')
        result = visa.setpoints(3, values)
        self.assertEqual(result, dict(identity="CHROMA 62000P", output_enabled=False,
                                      current_setpoint_a=.01))
        self.assertEqual(visa.dll.opened, [(41, b"COM10", 1, 1500)])
        self.assertEqual(visa.dll.writes, [
            b"*IDN?\n", b"CONF:OUTP?\n", b":SYST:ERR?\n", b"SOUR:CURR 0.01\n",
            b"*OPC?\n", b":SYST:ERR?\n", b"SOUR:CURR?\n", b"CONF:OUTP?\n",
        ])

    def test_current_rejection_stops_before_voltage_write(self):
        visa = self.fixture([b"CHROMA 62000P\n", b"OFF\n", b"0\n",
                             b"1\n", b'-222,"Data out of range"\n'])
        with self.assertRaisesRegex(RuntimeError, "Chroma error queue: -222"):
            visa.setpoints(1, ZERO_SETPOINTS)
        self.assertIn(b"SOUR:CURR 0.00\n", visa.dll.writes)
        self.assertNotIn(b"SOUR:VOLT 0.00\n", visa.dll.writes)
        self.assertEqual(visa.dll.closed, [42, 41])

    def test_mismatched_readback_stops_before_voltage_write(self):
        visa = self.fixture([b"CHROMA 62000P\n", b"OFF\n", b"0\n",
                             b"1\n", b"0\n", b"0.05\n", b"OFF\n"])
        with self.assertRaisesRegex(RuntimeError, "Setpoint readback differs"):
            visa.setpoints(1, ZERO_SETPOINTS)
        self.assertNotIn(b"SOUR:VOLT 0.00\n", visa.dll.writes)

    def test_bad_setpoints_are_rejected_without_a_session(self):
        self.assertEqual(parse_test_setpoints(b'{"voltage_v":0.10,"current_a":0.01}'),
                         dict(voltage_v=Decimal("0.10"), current_a=Decimal("0.01")))
        for body in (b'{"voltage_v":0,"current_a":0.001}',
                     b'{"voltage_v":0,"current_a":1}',
                     b'{"voltage_v":0,"current_a":true}',
                     b'{"voltage_v":0,"current_a":NaN}',
                     b'{"voltage_v":0,"current_a":0,"current_a":0}'):
            with self.assertRaises(ValueError):
                parse_test_setpoints(body)
        visa = self.fixture([])
        with self.assertRaises(ValueError):
            visa.setpoints(1, dict(voltage_v=Decimal(0), current_a=Decimal(20)))
        self.assertEqual(visa.dll.opened, [])


class RouteTests(unittest.TestCase):
    def test_only_explicit_authenticated_query_reaches_visa(self):
        calls = []
        server = HTTPServer(("127.0.0.1", 0), Handler)
        server.token = b"test-token"
        server.probe = lambda focale, readback: calls.append((focale, readback)) or {"identity": "CHROMA"}
        server.setpoints = lambda focale, values: calls.append((focale, values)) or {"output_enabled": False}
        worker = threading.Thread(target=server.serve_forever)
        worker.daemon = True
        worker.start()
        client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        headers = {"X-Chroma-Probe-Token": "test-token"}

        def request(method, path, request_headers=None, body=None):
            client.request(method, path, body=body, headers=request_headers or {})
            response = client.getresponse()
            return response.status, json.loads(response.read().decode("utf-8"))

        try:
            self.assertEqual(request("GET", "/")[0], 200)
            self.assertEqual(request("POST", "/focales/2/identify")[0], 403)
            self.assertEqual(request("POST", "/focales/2/output", headers)[0], 404)
            self.assertEqual(request("POST", "/focales/2/readback", headers, b"*RST")[0], 400)
            body = b'{"voltage_v":0,"current_a":0}'
            self.assertEqual(request("POST", "/focales/2/setpoints", headers, body)[0], 403)
            server.test_focale = 2
            self.assertEqual(request("POST", "/focales/1/setpoints", headers, body)[0], 403)
            self.assertEqual(request("POST", "/focales/2/setpoints", headers, b"*RCL 1")[0], 400)
            self.assertEqual(request("POST", "/focales/2/recall", headers)[0], 404)
            self.assertEqual(calls, [])
            status, result = request("POST", "/focales/2/identify", headers)
            self.assertEqual(status, 200)
            self.assertEqual(result["resource"], "COM11")
            self.assertEqual(request("POST", "/focales/2/setpoints", headers, body)[0], 200)
            self.assertEqual(calls, [(2, False), (2, ZERO_SETPOINTS)])
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            worker.join(3)


if __name__ == "__main__":
    unittest.main()
