'''Python 3.4 offline tests for VI receipt snapshots. No VI or network.'''
import copy
import unittest
from unittest.mock import patch

from elyse_agent import supervision_vi_commands as commands
from elyse_agent.supervision_vi_runtime import VICommandRuntime
from test_vi_commands import Clock, Transport


class RuntimeEfficiencyTests(unittest.TestCase):
    def setUp(self):
        self.transport = Transport()
        self.runtime = VICommandRuntime(self.transport, enabled=True)
        self.bridge = self.runtime.bridge
        self.addCleanup(self.bridge.close)
        self.bridge.clock = Clock()
        self.bridge.observe(dict(running=True, remote_enabled=True, vi_epoch='b' * 32,
                                 source_verified=True, handler_contract_verified=True,
                                 dps_busy=False))
        self.bridge.local_arm()

    def submit(self, index):
        request = dict(command_id=format(index, '032x'), session_id=self.bridge.session_id,
                       expected_revision=self.bridge.revision, operator_confirmed=True,
                       operation='modulator.general.start', value=None)
        return request, self.bridge.submit(request, self.bridge.issue_lease_nonblocking())

    def test_full_flat_window_uses_independent_copies_without_recursive_copy(self):
        submitted = [self.submit(i) for i in range(commands.RECEIPT_WINDOW)]
        with patch.object(commands, 'copy', wraps=copy) as copying:
            view = self.runtime.snapshot()['control']
            self.assertEqual(copying.deepcopy.call_count, 0)
        self.assertEqual(view['results'], [receipt for request, receipt in submitted])
        for receipt in view['results']:
            receipt.clear()
        self.assertEqual(self.runtime.snapshot()['control']['results'],
                         [receipt for request, receipt in submitted])
        request, expected = submitted[0]
        self.assertEqual(self.bridge.submit(request, None), dict(expected, duplicate=True))
        self.assertEqual(len(self.transport.calls), len(submitted))

    def test_mutable_native_error_remains_isolated_from_snapshot_and_duplicate(self):
        self.transport.receipt = dict(command_id=format(1, '032x'), vi_epoch='b' * 32,
                                      outcome='REJECTED', error=dict(messages=['busy']))
        request, expected = self.submit(1)
        receipt = self.runtime.snapshot()['control']['results'][0]
        self.assertEqual(receipt, expected)
        receipt['native_error']['messages'].append('edited')
        self.assertEqual(self.runtime.snapshot()['control']['results'], [expected])
        self.assertEqual(self.bridge.submit(request, None), dict(expected, duplicate=True))
        self.assertEqual(len(self.transport.calls), 1)

    def test_native_error_is_detached_before_transport_reuses_it(self):
        error = dict(messages=['busy'])
        self.transport.receipt = dict(command_id=format(1, '032x'), vi_epoch='b' * 32,
                                      outcome='REJECTED', error=error)
        request, expected = self.submit(1)
        error['messages'].clear()
        self.assertEqual(expected['native_error'], dict(messages=['busy']))
        self.assertEqual(self.bridge.snapshot()['results'], [expected])
        self.assertEqual(self.bridge.submit(request, None), dict(expected, duplicate=True))
        self.assertEqual(len(self.transport.calls), 1)

    def test_expiry_after_spill_keeps_the_window_until_next_admission(self):
        size = commands.RECEIPT_WINDOW
        first, unused = self.submit(1)
        for index in range(2, size + 1):
            self.submit(index)
        before = self.bridge.snapshot()
        make_room = self.bridge._make_room

        def slow_archive():
            make_room()
            self.bridge.clock.value += 2.1

        with patch.object(self.bridge, '_make_room', slow_archive):
            with self.assertRaisesRegex(RuntimeError, 'LEASE_EXPIRED'):
                self.submit(size + 1)
        control = self.runtime.snapshot()['control']
        self.assertEqual(control['ledger_size'], size)
        self.assertEqual(control['results'], before['results'])
        self.assertEqual(control['state_revision'], before['state_revision'])
        self.assertFalse(control['vi_current'])
        self.assertIsNone(self.bridge.issue_lease_nonblocking())
        control['results'][0].clear()
        self.assertEqual(self.bridge.snapshot()['results'], before['results'])
        self.assertTrue(self.bridge.submit(first, None)['duplicate'])
        self.assertEqual(len(self.transport.calls), size)

        self.bridge.observe(self.bridge._last_probe)
        unused, newest = self.submit(size + 1)
        control = self.bridge.snapshot()
        self.assertEqual(control['ledger_size'], size + 1)
        self.assertEqual(control['results'], before['results'][1:] + [newest])
        self.assertTrue(self.bridge.submit(first, None)['duplicate'])
        self.assertEqual(len(self.transport.calls), size + 1)


if __name__ == '__main__':
    unittest.main()
