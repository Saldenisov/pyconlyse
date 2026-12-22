"""Offline tests for the patched bridge. Python 3.4, no network or native VI."""
import json
import threading
import unittest

from elyse_agent.supervision_vi_runtime import VICommandRuntime
from elyse_agent.supervision_vi_dispatch import CommandDispatcher


class FakeTransport(object):
    def __init__(self):
        self.calls = []
        self.hold = False
        self.entered = threading.Event()
        self.release = threading.Event()
        self.unknown = False

    def signal(self, **message):
        self.calls.append(message['command_id'])
        if self.hold:
            self.entered.set()
            if not self.release.wait(3):
                raise TimeoutError('test barrier timed out')
        if self.unknown:
            raise TimeoutError('lost simulated receipt')
        return dict(command_id=message['command_id'], vi_epoch=message['vi_epoch'],
                    outcome='DISPATCHED')


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.runtime = VICommandRuntime(self.transport, enabled=True)
        self.b = self.runtime.bridge
        self.addCleanup(self.b.close)
        self.b.clock = lambda: 100.0
        self.b.observe(dict(running=True, remote_enabled=True, vi_epoch='c'*32,
                            source_verified=True, handler_contract_verified=True, dps_busy=False))
        self.b.local_arm()
        self.session = self.b.session_id

    def command(self, index):
        return dict(command_id=format(index, '032x'), session_id=self.session,
                    expected_revision=self.b.revision, operator_confirmed=True,
                    operation='magnets.deviated.1.increase', value=None)

    def run_range(self, start, end):
        for i in range(start, end):
            receipt = self.b.submit(self.command(i), self.b.issue_lease_nonblocking())
            self.assertEqual(receipt['outcome'], 'DISPATCHED')

    def test_receipt_window_is_not_the_deduplication_ledger(self):
        first = self.command(1)
        self.run_range(1, 256)
        stale = self.b.issue_lease_nonblocking()
        self.run_range(256, 257)
        with self.assertRaisesRegex(RuntimeError, 'LEASE_EXPIRED_OR_CONTEXT_CHANGED'):
            self.b.submit(self.command(257), stale)
        self.run_range(257, 514)
        view = self.runtime.snapshot()
        control = view['control']
        self.assertEqual(view['session_id'], self.session)
        self.assertEqual(control['session_id'], self.session)
        self.assertEqual(view['state_revision'], control['state_revision'])
        self.assertEqual(control['state_revision'], first['expected_revision'] + 2 * 513)
        self.assertEqual(control['ledger_size'], 513)
        self.assertIsNone(control['ledger_capacity'])
        self.assertEqual(control['receipt_window'], 256)
        self.assertEqual(len(self.b.records), 256)
        self.assertLess(len(json.dumps(view).encode('utf-8')), 262144)
        self.assertEqual([r['command_id'] for r in control['results']], self.transport.calls[-256:])
        self.assertTrue(self.b.submit(first, None)['duplicate'])
        with self.assertRaisesRegex(ValueError, 'REUSED'):
            self.b.submit(self.command(1), self.b.issue_lease_nonblocking())
        with self.assertRaisesRegex(RuntimeError, 'SESSION_CHANGED'):
            self.b.submit(dict(self.command(514), session_id='e'*32), self.b.issue_lease_nonblocking())
        self.assertEqual(len(self.transport.calls), 513)

    def test_in_flight_at_boundary_never_overlaps_or_rearms(self):
        self.run_range(1, 256)
        self.transport.hold = True
        dispatcher = CommandDispatcher(self.b, reply_timeout=4.0)
        dispatcher.start()
        self.addCleanup(dispatcher.close)
        receipt = []
        lease = self.b.issue_lease_nonblocking()
        worker = threading.Thread(target=lambda: receipt.append(dispatcher.submit(self.command(256), lease)))
        worker.start()
        try:
            self.assertTrue(self.transport.entered.wait(2))
            self.assertTrue(dispatcher.status()['active'])
            self.assertEqual(self.b.snapshot()['reason'], 'VI_COMMAND_IN_FLIGHT')
            self.assertIsNone(self.b.issue_lease_nonblocking())
            self.b.local_disarm()
        finally:
            self.transport.release.set()
            worker.join(3)
        self.assertEqual(receipt[0]['outcome'], 'DISPATCHED')
        self.assertFalse(self.b.snapshot()['armed'])
        self.assertIsNone(self.b.issue_lease_nonblocking())
        self.assertEqual(len(self.transport.calls), 256)

    def test_uncertainty_remains_latched_after_window_fills(self):
        self.run_range(1, 257)
        self.transport.unknown = True
        last = self.command(257)
        self.assertEqual(self.b.submit(last, self.b.issue_lease_nonblocking())['outcome'], 'UNKNOWN')
        control = self.runtime.snapshot()['control']
        self.assertEqual(control['results'][-1]['outcome'], 'UNKNOWN')
        self.assertTrue(control['unknown'])
        self.assertFalse(control['armed'])
        self.assertIsNone(self.b.issue_lease_nonblocking())
        self.assertTrue(self.b.submit(last, None)['duplicate'])
        with self.assertRaisesRegex(RuntimeError, 'UNKNOWN'):
            self.b.submit(self.command(258), None)
        self.assertEqual(len(self.transport.calls), 257)

    def test_unlimited_session_and_replay_after_disk_spill(self):
        first = self.command(1)
        self.run_range(1, 10001)
        self.assertEqual(self.b.snapshot()['reason'], '')
        self.assertEqual(self.b.snapshot()['ledger_size'], 10000)
        self.assertEqual(len(self.b.records), 256)
        self.assertTrue(self.b.submit(first, None)['duplicate'])
        with self.assertRaisesRegex(ValueError, 'REUSED'):
            self.b.submit(self.command(1), self.b.issue_lease_nonblocking())
        self.assertEqual(len(self.transport.calls), 10000)

    def test_explicit_capacity_is_still_supported(self):
        self.b.capacity = 4096
        first = self.command(1)
        self.run_range(1, 4097)
        self.assertEqual(self.b.snapshot()['reason'], 'VI_COMMAND_LEDGER_FULL')
        self.assertIsNone(self.b.issue_lease_nonblocking())
        with self.assertRaisesRegex(RuntimeError, 'LEDGER_FULL'):
            self.b.submit(self.command(4097), None)
        self.assertTrue(self.b.submit(first, None)['duplicate'])
        self.assertEqual(len(self.transport.calls), 4096)

    def test_unavailable_history_fails_closed_before_dispatch(self):
        self.run_range(1, 258)
        self.b._archive.execute('DROP TABLE receipts')
        with self.assertRaisesRegex(RuntimeError, 'HISTORY_UNAVAILABLE'):
            self.b.submit(self.command(258), self.b.issue_lease_nonblocking())
        self.assertIsNone(self.b.issue_lease_nonblocking())
        self.assertEqual(self.b.snapshot()['reason'], 'VI_COMMAND_HISTORY_UNAVAILABLE')
        self.assertEqual(len(self.transport.calls), 257)

    def test_slow_archive_does_not_extend_lease(self):
        first = self.command(1)
        self.run_range(1,257)
        make_room = self.b._make_room
        def delayed():
            make_room()
            self.b.clock = lambda: 102.1
        self.b._make_room = delayed
        with self.assertRaisesRegex(RuntimeError, 'LEASE_EXPIRED'):
            self.b.submit(self.command(257),self.b.issue_lease_nonblocking())
        self.assertTrue(self.b.submit(first, None)['duplicate'])
        self.assertEqual(len(self.transport.calls),256)


if __name__ == '__main__':
    unittest.main()
