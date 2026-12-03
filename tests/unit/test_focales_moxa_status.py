import unittest

from legacy.xp_acq_control.focales_moxa_status import read_status


class SerialTranscript(object):
    def __init__(self, replies, writes, closed):
        self.replies = replies
        self.writes = writes
        self.closed = closed
        self.pending = b""
        self.port = None

    def open(self):
        pass

    @property
    def in_waiting(self):
        return len(self.pending)

    def write(self, data):
        self.writes.append((self.port, data))
        self.pending = self.replies[self.port][data]
        return len(data)

    def read(self, length):
        chunk, self.pending = self.pending[:length], self.pending[length:]
        return chunk

    def close(self):
        self.closed.append(self.port)


class FocalesMoxaStatusTests(unittest.TestCase):
    def setUp(self):
        self.writes = []
        self.closed = []
        self.replies = {port: {b"*IDN?\n": b"CHROMA 62012P-80-60,01.00\n",
                              b"CONF:OUTP?\n": b"OFF\r\n", b"SOUR:CURR?\n": b"0.01\n",
                              b"MEAS:CURR?\n": b"0.000\n"}
                        for port in ("COM12", "COM11", "COM10")}

    def read(self):
        return read_status(lambda **options: SerialTranscript(self.replies, self.writes, self.closed))

    def test_fixed_read_only_queries_distinguish_setpoint_and_measured_current(self):
        result = self.read()
        self.assertTrue(result["complete"])
        self.assertTrue(result["all_reported_off"])
        for row in result["supplies"]:
            self.assertEqual((row["setpoint_a"], row["measured_a"]), (.01, 0))
        self.assertEqual(self.writes, [(port, cmd) for port in ("COM12", "COM11", "COM10")
                                      for cmd in (b"*IDN?\n", b"CONF:OUTP?\n", b"SOUR:CURR?\n", b"MEAS:CURR?\n")])
        self.assertEqual(self.closed, ["COM12", "COM11", "COM10"])

    def test_unrecognized_peer_and_invalid_output_cannot_be_reported_off(self):
        self.replies["COM12"][b"*IDN?\n"] = b"OTHER DEVICE\n"
        self.replies["COM11"][b"CONF:OUTP?\n"] = b"UNKNOWN\n"
        result = self.read()
        self.assertFalse(result["all_reported_off"])
        self.assertFalse(result["complete"])
        self.assertEqual([row["output"] for row in result["supplies"]], ["UNKNOWN", "UNKNOWN", "OFF"])
        self.assertEqual([cmd for port, cmd in self.writes if port == "COM12"], [b"*IDN?\n"])
        self.assertEqual(self.closed, ["COM12", "COM11", "COM10"])


if __name__ == "__main__":
    unittest.main()
