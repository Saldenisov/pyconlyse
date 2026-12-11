"""Everest receiver proof: authenticated, bounded RAM, telemetry-only loopback."""
import copy
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

from DeviceServers.control.elyse_acq.telemetry_sink import TelemetrySinkServer, TelemetrySinkStore
from legacy.xp_acq_agent.elyse_agent.labview_telemetry import LabviewTelemetryStore
from legacy.xp_acq_agent.elyse_agent.telemetry_relay import TelemetryOutbox, TelemetryRelay, sign
from legacy.xp_acq_agent.elyse_agent.shared_state import BANKS, MAX_XML_BYTES, LatestSnapshotOutbox

KEY = b'fixture-key-not-a-production-secret-0123456789'


def packet(sequence=0):
    return dict(session_id='fixture-session', publication='C1NI6071E', sequence=sequence,
                source_seconds_1904=3870000000.25, producer_kind='fixture', data=[1.5, None, -0.2],
                error=dict(status=False, code=0, source=''))


def request(body, key=KEY):
    signed = dict(body=body, nonce='a' * 32)
    return dict(signed, signature=sign(key, 'ACQ-TELEMETRY-REQUEST-1', signed))


class SinkTests(unittest.TestCase):
    def test_fixture_only_filter_rejects_real_producer_claim_before_acceptance(self):
        store = TelemetrySinkStore(KEY, permitted_producer_kind='fixture')
        body = self.box.peek()
        body['packet']['producer_kind'] = 'copied_acquisition'
        with self.assertRaisesRegex(ValueError, 'producer kind'):
            store.accept(request(body))
        self.assertEqual(store.snapshot()['received_this_process'], 0)
        self.assertEqual(store.snapshot()['publications'], {})
        body['packet']['producer_kind'] = 'fixture'
        self.assertTrue(store.accept(request(body))['body']['accepted'])
        self.assertEqual(store.snapshot()['permitted_producer_kind'], 'fixture')
        store.close()
        with self.assertRaises(ValueError):
            TelemetrySinkStore(KEY, permitted_producer_kind='hardware')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'fixture.sqlite'
        self.now = [10.0]
        self.store = TelemetrySinkStore(KEY, clock=lambda: self.now[0])
        self.box = TelemetryOutbox(clock=lambda: self.now[0])
        self.box.enqueue(json.dumps(packet()), '2026-10-12T10:00:00Z')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_ack_lost_retry_is_ram_duplicate_and_never_refreshes_age(self):
        first = self.store.accept(request(self.box.peek()))
        self.assertFalse(first['body']['duplicate'])
        self.assertFalse(first['body']['durable'])
        self.assertEqual(first['body']['storage_mode'], 'ram_latest')
        self.now[0] += 5
        second = self.store.accept(request(self.box.peek()))
        self.assertTrue(second['body']['duplicate'])
        snapshot = self.store.snapshot()['publications']['C1NI6071E']
        self.assertEqual(snapshot['age_seconds'], 5)
        self.assertTrue(snapshot['stale'])
        self.store.close()
        self.store = TelemetrySinkStore(KEY)
        self.assertEqual(self.store.snapshot()['publications'], {})
        self.assertFalse(self.store.accept(request(self.box.peek()))['body']['duplicate'])
        self.assertFalse(self.path.exists())

    def test_wrong_key_malformed_packet_changed_content_and_out_of_order_rejected(self):
        original = self.box.peek()
        with self.assertRaises(ValueError):
            self.store.accept(request(original, b'wrong-key-not-a-production-secret-0123456789'))
        for mutate in (lambda b: b.update(schema_version=True),
                       lambda b: b['packet'].update(sequence=True),
                       lambda b: b['packet'].update(extra='write')):
            value = copy.deepcopy(original)
            mutate(value)
            with self.assertRaises(Exception):
                self.store.accept(request(value))
        self.store.accept(request(original))
        out_of_order = copy.deepcopy(original)
        out_of_order['message_id'] = 3
        with self.assertRaisesRegex(ValueError, 'out of order'):
            self.store.accept(request(out_of_order))
        changed = copy.deepcopy(original)
        changed['packet']['data'] = [99]
        with self.assertRaises(ValueError):
            self.store.accept(request(changed))
        self.assertEqual(self.store.snapshot()['received_this_process'], 1)

    def test_backlog_is_stale_at_receipt_not_mislabeled_fresh(self):
        self.now[0] += 6
        self.store.accept(request(self.box.peek()))
        value = self.store.snapshot()['publications']['C1NI6071E']
        self.assertTrue(value['stale'])
        self.assertEqual(value['age_seconds'], 6)

    def test_all_19_observed_publications_and_source_site_preserved(self):
        self.box = TelemetryOutbox()
        value = dict(packet(), publication='C6NI6703', data=[0.5], source_site='uid-16580')
        self.box.enqueue(json.dumps(value), 'fixture UTC')
        self.store.accept(request(self.box.peek()))
        snapshot = self.store.snapshot()
        self.assertEqual(snapshot['publications']['C6NI6703']['source_site'], 'uid-16580')
        self.assertFalse(snapshot['hardware_writes'])
        self.assertFalse(snapshot['physical_measurements_verified'])

    def test_loopback_xp_store_fifo_relay_everest_ram_full_path(self):
        server = TelemetrySinkServer(('127.0.0.1', 0), self.store, permitted_peers=('127.0.0.1',))
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
        thread.start()
        try:
            xp_store = LabviewTelemetryStore('fixture-session')
            relay = TelemetryRelay(xp_store.outbox, server.server_address, KEY)
            for sequence in range(3):
                xp_store.ingest(packet(sequence), '127.0.0.1:1')
            for sequence in range(3):
                self.assertTrue(relay.send_once())
                self.assertEqual(self.store.snapshot()['publications']['C1NI6071E']['sequence'], sequence)
            self.assertEqual(xp_store.outbox.status()['everest_acknowledged'], 3)
            self.assertEqual(xp_store.outbox.status()['pending'], 0)
        finally:
            server.shutdown()
            thread.join(3)
            server.server_close()

    def test_no_sqlite_files_or_unbounded_message_history(self):
        self.box = TelemetryOutbox()
        with patch('sqlite3.connect', side_effect=AssertionError('SQLite forbidden')):
            for sequence in range(200):
                self.box.enqueue(json.dumps(packet(sequence)), 'fixture UTC')
                body = self.box.peek()
                self.store.accept(request(body))
                self.box.acknowledge(body['relay_id'], body['message_id'])
            snapshot = self.store.snapshot()
            self.assertEqual(snapshot['received_this_process'], 200)
            self.assertEqual(len(snapshot['publications']), 1)
            self.assertEqual(len(self.store.relays), 1)
            self.assertFalse(snapshot['durable'])
            self.assertFalse(snapshot['history_available'])
            self.assertTrue(snapshot['reset_on_restart'])
            self.assertEqual(list(Path(self.temp.name).iterdir()), [])

    def test_restart_accepts_current_xp_head_without_requiring_id_one(self):
        self.store.accept(request(self.box.peek()))
        first = self.box.peek()
        self.box.acknowledge(first['relay_id'], first['message_id'])
        self.box.enqueue(json.dumps(packet(1)), 'fixture UTC')
        session = self.store.snapshot()['receiver_session']
        self.store.close()
        self.store = TelemetrySinkStore(KEY)
        self.assertNotEqual(self.store.snapshot()['receiver_session'], session)
        self.assertEqual(self.store.snapshot()['publications'], {})
        ack = self.store.accept(request(self.box.peek()))
        self.assertEqual(ack['body']['message_id'], 2)
        self.assertFalse(ack['body']['duplicate'])
        old = copy.deepcopy(first)
        with self.assertRaisesRegex(ValueError, 'out of order'):
            self.store.accept(request(old))

    def test_relay_identity_limit_rejects_new_without_forgetting_duplicates(self):
        self.store.close()
        self.store = TelemetrySinkStore(KEY, max_relays=2)
        body = self.box.peek()
        self.store.accept(request(body))
        second = dict(body, relay_id='b' * 32)
        self.store.accept(request(second))
        with self.assertRaisesRegex(ValueError, 'capacity reached'):
            self.store.accept(request(dict(body, relay_id='c' * 32)))
        self.assertTrue(self.store.accept(request(body))['body']['duplicate'])
        self.assertEqual(self.store.snapshot()['relay_sessions'], 2)
        self.assertEqual(self.store.snapshot()['rejections'], {'relay_session_limit': 1})

    def test_copied_snapshot_replay_and_retired_boot_cannot_refresh_age(self):
        self.store.close()
        self.store = TelemetrySinkStore(KEY, clock=lambda: self.now[0], max_relays=2,
                                       permitted_producer_kind='copied_acquisition')
        old = self.box.peek()
        old['packet'].update(publication='ACQ_SHARED_STATE', producer_kind='copied_acquisition', sequence=18)
        old['packet']['data'] = dict(snapshot_version=1, capture_kind='sequential_local_controls',
            timestamp_origin='xp_receipt_not_card_sample', banks=[
                dict(publication=bank, lv_type={'type': 'LvVariant'}, data=[1.5],
                     error=dict(status=False, code=0, source='')) for bank in BANKS])
        self.store.accept(request(old))
        self.now[0] += 2
        replay = dict(old, message_id=2)
        with self.assertRaisesRegex(ValueError, 'sequence'):
            self.store.accept(request(replay))
        self.assertTrue(self.store.snapshot()['publications'][BANKS[0]]['stale'])

        new = dict(replay, packet=dict(old['packet'], session_id='new-boot', sequence=0))
        self.store.accept(request(new))
        with self.assertRaisesRegex(ValueError, 'Retired'):
            self.store.accept(request(dict(old, message_id=3)))
        with self.assertRaisesRegex(ValueError, 'producer session capacity'):
            self.store.accept(request(dict(new, message_id=3, packet=dict(new['packet'], session_id='third-boot'))))
        status = self.store.snapshot()
        self.assertEqual(status['producer_session'], 'new-boot')
        self.assertEqual(status['producer_sessions'], 2)
        self.assertEqual(status['rejections'], {'replayed_sequence': 1, 'retired_producer_session': 1,
                                                'producer_session_limit': 1})

    def test_fifo_reports_byte_and_count_capacity_without_dropping_head(self):
        for capacity, max_bytes, reason in [(3, 5, 'byte_limit'), (1, 100, 'entry_limit')]:
            clock = [0.]
            box = TelemetryOutbox(capacity=capacity, max_bytes=max_bytes, clock=lambda: clock[0])
            box.enqueue('123', 'fixture UTC')
            clock[0] = 2.
            with self.assertRaisesRegex(ValueError, 'FIFO full'):
                box.enqueue('456', 'fixture UTC')
            status = box.status()
            self.assertEqual(status['last_enqueue_rejection'], reason)
            self.assertEqual((status['pending_bytes'], status['oldest_pending_age_seconds']), (3, 2.))
            self.assertEqual(box.peek()['packet'], 123)

    def test_unified_source_switch_uses_sequence_in_the_same_boot(self):
        from legacy.xp_acq_control.elyse_agent import native_telemetry
        from tests.unit.test_acq_standard_telemetry import state

        native_formats = {name: (layout[3], layout[5]) for name, layout in native_telemetry.INPUTS.items()}
        native_formats.update({name: layout[-2:] for name, layout in native_telemetry.COMMANDS.items()})
        schemas = {name: dict(type='LvVariant', contained_type=dict(type='Cluster', name=name, fields=[
            dict(type=kind) for _ in range(count)])) for name, (count, kind) in native_formats.items()}
        schemas.update({name: dict(type='LvVariant') for name in set(BANKS) - set(schemas)})
        self.store.close()
        self.store = TelemetrySinkStore(KEY, clock=lambda: self.now[0], permitted_producer_kind='unified_acquisition')
        with patch.object(native_telemetry, '_SCHEMA', schemas):
            native = native_telemetry.standard_packet(state(), 6)
            native['source_site'] = 'xp_unified_python_owner_27_banks'
            copied = copy.deepcopy(native)
            copied.update(sequence=5, producer_kind='copied_acquisition', source_site='xp_unified_labview_bridge_27_banks')
            copied['data'].update(capture_kind='sequential_local_controls', timestamp_origin='xp_receipt_not_card_sample')
            first = dict(self.box.peek(), packet=copied)
            self.store.accept(request(first))
            self.assertEqual(self.store.snapshot()['source'], 'copied_labview_telemetry')
            self.store.accept(request(dict(first, message_id=2, packet=native)))
            with self.assertRaisesRegex(ValueError, 'sequence'):
                self.store.accept(request(dict(first, message_id=3)))
        latest = self.store.snapshot()
        self.assertEqual(latest['source'], 'python_daqmx_acquisition')
        self.assertEqual(latest['last_receipt']['producer_sequence'], 6)
        self.assertTrue(all(bank['producer_kind'] == 'python_acquisition' for bank in latest['publications'].values()))
        self.assertIsNone(latest['publications']['EPS']['data'])

    def test_snapshot_outbox_bounds_bytes_and_keeps_inflight_on_overflow(self):
        box = LatestSnapshotOutbox(clock=lambda: self.now[0])
        box.enqueue('1', 'fixture UTC')
        first = box.peek()
        self.now[0] += 1
        box.enqueue('22', 'fixture UTC')
        box.enqueue('333', 'fixture UTC')
        with self.assertRaisesRegex(ValueError, 'exceeds limit'):
            box.enqueue('0' * (MAX_XML_BYTES + 1), 'fixture UTC')
        status = box.status()
        self.assertEqual((status['pending'], status['pending_bytes'], status['oldest_pending_age_seconds']), (2, 4, 1))
        self.assertEqual((status['replaced_pending'], status['rejected_oversized']), (1, 1))
        self.assertEqual(box.peek()['packet'], first['packet'])
        box.acknowledge(first['relay_id'], first['message_id'])
        self.assertEqual(box.peek()['packet'], 333)

    def test_close_prevents_new_receipts_and_snapshot_cannot_mutate_store(self):
        self.store.accept(request(self.box.peek()))
        snapshot = self.store.snapshot()
        snapshot['publications']['C1NI6071E']['data'][0] = 99
        self.assertEqual(self.store.snapshot()['publications']['C1NI6071E']['data'][0], 1.5)
        self.store.close()
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            self.store.accept(request(self.box.peek()))

    def test_invalid_relay_limits_rejected(self):
        for limit in (True, 0, -1, 1025, 1.5):
            with self.assertRaises(ValueError):
                TelemetrySinkStore(KEY, max_relays=limit)


if __name__ == '__main__':
    unittest.main()
