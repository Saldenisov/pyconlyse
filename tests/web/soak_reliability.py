"""Run the same offline reliability workload against any local Git checkout.

Run this script from the source checkout under test. Each simulated Web boot
uses a child process with a Flask test client and no live device connections.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import active_count
from time import perf_counter, sleep
from types import SimpleNamespace

import pytest


LOST_ID = 'e' * 32
BOOT_ID = 'f' * 32
PERIOD = .1


def load_modules():
    sys.path.insert(0, str(Path.cwd()))
    from tests.web import test_acq_control_api as control
    from tests.web import test_acq_telemetry_api as telemetry
    return control, telemetry


def packet(sequence, source_utc, banks):
    return dict(session_id='fixture-producer', publication='ACQ_SHARED_STATE', sequence=sequence,
                source_seconds_1904=source_utc, producer_kind='copied_acquisition',
                error=dict(status=False, code=0, source=''), data=dict(snapshot_version=1,
                capture_kind='sequential_local_controls', timestamp_origin='xp_receipt_not_card_sample',
                banks=[dict(publication=name, data=[sequence, False], lv_type=dict(type='LvVariant'),
                            error=dict(status=False, code=0, source='')) for name in banks]))


def run_boot(scratch, first, last, total):
    control, telemetry = load_modules()
    from scripts.refactor.pytest_network_guard import install_network_guard
    from DeviceServers.control.elyse_acq.telemetry_sink import TelemetrySinkStore
    from legacy.xp_acq_agent.elyse_agent.telemetry_relay import TelemetryOutbox, sign
    from acq_camera_broker import CameraFrameBroker, unavailable
    from treatment_queue_store import TreatmentQueueStore
    from treatment_state_repository import TreatmentStateRepository
    import h5py
    import numpy as np
    from flask_jwt_extended import create_access_token

    key = b'synthetic-soak-receiver-key-0000000000'
    now = [first * PERIOD]
    sink = TelemetrySinkStore(key, clock=lambda: now[0])
    outbox = TelemetryOutbox(clock=lambda: now[0])
    captured = {}
    outcomes, readings = Counter(), Counter()
    maximum = Counter()
    pending = []
    fail_write = total * 3 // 5
    receiver_at = total // 6
    lost_at = total * 2 // 5
    pause_at = max(0, receiver_at - 24)

    @contextmanager
    def push(receive, **_):
        captured['receive'] = receive
        yield

    broker = CameraFrameBroker(lambda _: unavailable(), lambda: {}, frame_events=push)
    workers_before = active_count()
    repository = TreatmentStateRepository(scratch / 'treatment.sqlite3')
    queue = TreatmentQueueStore(repository)
    source = scratch / 'source.h5'
    if not source.exists():
        with h5py.File(source, 'x') as file:
            file['raw_data'] = np.arange(64).reshape(4, 4, 4)

    def reduce_data(job_id, recipe):
        with h5py.File(source, 'r') as file:
            average = float(np.mean(file['raw_data'][:]))
        path = Path(recipe['output']['path'])
        if recipe.get('write_refused'):
            raise PermissionError('synthetic filesystem write refusal')
        with path.open('x') as output:
            output.write(f'{average}\n')
        return {'result': {'average': average}, 'saved': {'save_path': str(path)}}

    def wait_for_queue():
        deadline = perf_counter() + 5.
        while queue.snapshot('soak')['running'] and perf_counter() < deadline:
            sleep(.01)
        assert not queue.snapshot('soak')['running'], 'treatment worker retained at teardown'

    def enqueue(tick, *, refused=False):
        queue.enqueue('soak', {'name': f'tick-{tick}', 'output': {'path': str(scratch / f'{tick}.dat')},
                               'write_refused': refused})
        queue.start('soak', reduce_data)

    with pytest.MonkeyPatch.context() as patch:
        install_network_guard(patch)
        setup = control.setup_api.__wrapped__(patch, scratch)
        app, client, headers, view, _, proxy = setup
        app.register_blueprint(telemetry.api.acq_telemetry_api)
        app.extensions['supervision_camera_broker'] = broker
        patch.setattr(proxy, 'read_attributes', lambda _: [SimpleNamespace(has_failed=False, value='ON'),
            SimpleNamespace(has_failed=False, value=json.dumps(sink.snapshot()))], raising=False)
        if hasattr(telemetry.api, 'monotonic'):
            patch.setattr(telemetry.api, 'monotonic', lambda: now[0])

        def browser():
            started = perf_counter()
            tab = app.test_client()
            telemetry_reply = tab.get(telemetry.URL)
            assert telemetry_reply.status_code == 200
            data = telemetry_reply.json
            video = tab.get(telemetry.URL + '/video?channel=2&scale=2')
            assert video.status_code == 200
            banks = data['snapshot']['publications'].values()
            age = max((bank['age_seconds'] for bank in banks), default=0.)
            return data['quality'], age, (video.json.get('frame') or {}).get('sequence', 0), perf_counter() - started

        def observe(wait=False):
            for future in pending[:]:
                if wait or future.done():
                    quality, age, sequence, elapsed = future.result(timeout=5)
                    readings[quality] += 1
                    readings['video_available'] += int(sequence > 0)
                    maximum['age_seconds'] = max(maximum['age_seconds'], age)
                    maximum['browser_seconds'] = max(maximum['browser_seconds'], elapsed)
                    pending.remove(future)

        def send(command_id, *, lost=False, duplicate=False):
            proxy.fail = lost
            previous = len(control.writes(setup))
            started = perf_counter()
            response = control.post(setup, control.request_command(command_id=command_id))
            maximum['command_seconds'] = max(maximum['command_seconds'], perf_counter() - started)
            assert response.status_code == 200, response.json
            receipt = response.json['receipt']
            assert receipt['outcome'] == ('INDETERMINATE' if lost or duplicate else 'QUEUED'), receipt
            assert len(control.writes(setup)) == previous + int(not duplicate)
            outcomes['deduplicated' if duplicate else receipt['outcome']] += 1
            proxy.fail = False

        def reconcile(command_id):
            view['runtime']['control']['results'] = [dict(control.request_command(command_id=command_id),
                outcome='COMPLETED', hardware_acknowledged=False)]
            response = client.get(control.ROOT)
            assert any(row['command_id'] == command_id and row['outcome'] == 'COMPLETED'
                       for row in response.json['commands']), response.json
            view['runtime']['control']['results'] = []
            outcomes['reconciled'] += 1

        def set_test_token(expires_delta=None):
            with app.app_context():
                token = create_access_token(identity='operator-test', expires_delta=expires_delta)
            headers['Authorization'] = f'Bearer {token}'

        def reject_expired_test_token(command_id):
            previous = len(control.writes(setup))
            set_test_token(timedelta(seconds=-30))
            try:
                response = control.post(setup, control.request_command(command_id=command_id))
                assert response.status_code == 401, response.json
                assert len(control.writes(setup)) == previous
            finally:
                set_test_token()
            outcomes['expired_token_rejected'] += 1

        broker.start()
        try:
            ready = perf_counter() + 2.
            while 'receive' not in captured and perf_counter() < ready:
                sleep(.01)
            assert 'receive' in captured
            if first:
                send(BOOT_ID, duplicate=True)
                reconcile(BOOT_ID)
            with ThreadPoolExecutor(max_workers=2) as browsers:
                began = perf_counter()
                for tick in range(first, last):
                    sleep(max(0., began + (tick - first) * PERIOD - perf_counter()))
                    now[0] = tick * PERIOD
                    if tick == receiver_at:
                        sink.close()
                        sink = TelemetrySinkStore(key, clock=lambda: now[0])
                        print(json.dumps({'fault': 'fake_receiver_recreated', 'tick': tick}), flush=True)
                    if tick % 3 == 0 and not pause_at <= tick < receiver_at + 8:
                        shift = 3600 if total // 4 <= tick < total // 3 else -3600 if tick >= total // 3 else 0
                        encoded = json.dumps(packet(tick, 3_900_000_000 + now[0] + shift, telemetry.api.BANKS))
                        outbox.enqueue(encoded, '2026-12-12T12:00:00+00:00')
                        status = outbox.status()
                        maximum['telemetry_queue_entries'] = max(maximum['telemetry_queue_entries'], status['pending'])
                        maximum['telemetry_queue_bytes'] = max(maximum['telemetry_queue_bytes'], status['pending_bytes'])
                        head = outbox.peek()
                        signed = dict(body=head, nonce=f'{tick:032x}')
                        ack = sink.accept(dict(signed, signature=sign(key, 'ACQ-TELEMETRY-REQUEST-1', signed)))['body']
                        outbox.acknowledge(ack['relay_id'], ack['message_id'])
                        readings['published'] += 1
                    frame = dict(sequence=tick + 1, channel=2, width=4, height=4,
                                 capture_session_id='a' * 32, source='python_supervision_ni1409',
                                 data='AAAAAAAAAAAAAAAAAAAAAA==')
                    captured['receive'](lambda frame=frame: dict(owner='supervision', available=True, stale=False,
                                                                 age_seconds=0., channel=2, frame=frame))
                    observe()
                    if tick % 4 == 0 and not pending:
                        pending = [browsers.submit(browser) for _ in range(2)]
                    if tick == total // 2:
                        reject_expired_test_token(f'{tick + 1:032x}')
                    elif tick > first and (tick - first) % 6000 == 0:
                        set_test_token()
                    if tick == lost_at:
                        send(LOST_ID, lost=True)
                        send(LOST_ID, duplicate=True)
                        reconcile(LOST_ID)
                        print(json.dumps({'fault': 'command_reply_lost', 'tick': tick}), flush=True)
                    elif tick % 50 == 0:
                        send(f'{tick + 1:032x}')
                    if tick == fail_write or tick % 150 == 0:
                        enqueue(tick, refused=tick == fail_write)
                    maximum['queue_jobs'] = max(maximum['queue_jobs'], queue.snapshot('soak')['pending_count'])
                    maximum['camera_queue_entries'] = max(maximum['camera_queue_entries'], len(broker.pending_events))
                    maximum['threads'] = max(maximum['threads'], active_count())
                observe(wait=True)
            wait_for_queue()
            if last < total:
                send(BOOT_ID, lost=True)
            failed = [job for job in queue.snapshot('soak')['jobs'] if job['status'] == 'failed']
            if last > fail_write:
                assert any('synthetic filesystem write refusal' in job.get('error', '') for job in failed)
            frames = dict(produced=last - first, processed=broker.event_reads, dropped=broker.event_drops,
                          pending=len(broker.pending_events))
        finally:
            assert broker.close()
            sink.close()
        # A treatment job publishes running=False just before the worker exits.
        deadline = perf_counter() + 2.
        while active_count() > workers_before and perf_counter() < deadline:
            sleep(.01)
        remaining_workers = active_count() - workers_before
        assert remaining_workers == 0
        print(json.dumps(dict(boot=[first, last], readings=readings, commands=outcomes, maxima=maximum,
                              dispatches=len(control.writes(setup)), pending_treatment=queue.snapshot('soak')['pending_count'],
                              frames=frames, remaining_workers=remaining_workers)), flush=True)


def audit_log(path, ticks):
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    boots = [row for row in rows if 'boot' in row]
    assert [row['boot'] for row in boots] == [[0, ticks * 4 // 5], [ticks * 4 // 5, ticks]]
    assert {'fault': 'fake_receiver_recreated', 'tick': ticks // 6} in rows
    assert {'fault': 'command_reply_lost', 'tick': ticks * 2 // 5} in rows
    readings, commands, frames, maxima = (Counter() for _ in range(4))
    for row in boots:
        readings.update(row['readings'])
        commands.update(row['commands'])
        frames.update(row['frames'])
        maxima |= Counter(row['maxima'])
        assert row['readings'].get('FRESH', 0) > 0
        assert row['pending_treatment'] == row['remaining_workers'] == 0
        assert row['dispatches'] == sum(row['commands'].get(state, 0) for state in ('INDETERMINATE', 'QUEUED'))
    assert readings['STALE'] > 0 and readings['WAITING'] > 0
    assert commands['INDETERMINATE'] == commands['reconciled'] == commands['deduplicated'] == 2
    assert commands['expired_token_rejected'] == 1
    assert frames['produced'] == ticks == frames['processed'] + frames['dropped'] + frames['pending']
    assert maxima['telemetry_queue_entries'] <= 1 and maxima['camera_queue_entries'] <= 8
    print(json.dumps(dict(readings=readings, commands=commands, frames=frames, maxima=maxima)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=int, default=1800)
    parser.add_argument('--check-log', type=Path, help='Validate a finished run and print the combined metrics')
    parser.add_argument('--boot', nargs=4, metavar=('PATH', 'START', 'END', 'TOTAL'))
    args = parser.parse_args()
    if args.boot:
        path, first, last, total = args.boot
        run_boot(Path(path), int(first), int(last), int(total))
        return
    if args.seconds < 20:
        parser.error('Use at least 20 seconds to allow the stale window')
    ticks = args.seconds * 10
    if args.check_log:
        audit_log(args.check_log, ticks)
        return
    split = ticks * 4 // 5
    with TemporaryDirectory(prefix='pyconlyse-pr8-soak-') as scratch:
        for first, last in ((0, split), (split, ticks)):
            subprocess.run([sys.executable, str(Path(__file__).resolve()), '--boot', scratch,
                            str(first), str(last), str(ticks)], check=True)


if __name__ == '__main__':
    main()
