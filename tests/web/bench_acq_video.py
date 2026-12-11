"""Software-only video fixture. Run with python -m tests.web.bench_acq_video.

Each case uses a private socket pair, a fake command proxy, the real Web
broker/SSE/preview path, and the frontend codec with an in-memory pixel sink.
"""

import argparse
import base64
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import json
from pathlib import Path
import socket
import struct
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter, process_time, sleep
import zlib

import pytest

from scripts.refactor.pytest_network_guard import install_network_guard
from tests.web.test_acq_control_api import post, request_command, setup_api, writes
from tests.web.test_acq_video_read_only import CameraFrameBroker, api, camera_value
from acq_camera_broker import gzip_events, unavailable
from supervision_diagnostics import DiagnosticsService, UnavailableDiagnosticsStore


CODEC = Path(__file__).resolve().parents[2] / 'web/frontend/src/components/acquisitionVideoU8.js'
PIXEL_SINK = '''
import fs from 'node:fs';
import readline from 'node:readline';
const code = fs.readFileSync(process.argv[1]).toString('base64');
const { decodeSupervisionVideo, grayscaleRgba } = await import('data:text/javascript;base64,' + code);
const lines = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
const start = process.cpuUsage();
let decoded = 0, drawn = 0, decodeSeconds = 0, drawSeconds = 0, pixels;
for await (const line of lines) {
  const payload = JSON.parse(line);
  const decoding = performance.now();
  const { frame } = decodeSupervisionVideo(payload, {preview: true});
  if (!frame) continue;
  decoded += 1;
  const drawing = performance.now();
  decodeSeconds += (drawing - decoding) / 1000;
  const rgba = grayscaleRgba(frame.pixels);
  pixels ??= new Uint8ClampedArray(rgba.length);
  pixels.set(rgba);
  drawn += 1;
  drawSeconds += (performance.now() - drawing) / 1000;
}
const cpu = process.cpuUsage(start);
console.log(JSON.stringify({decoded, drawn, decodeSeconds, drawSeconds, cpuSeconds: (cpu.user + cpu.system) / 1e6}));
'''


def percentile(values, proportion):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(proportion * len(ordered)))] if ordered else None


def consume(broker, duration, pause, born_at, ready):
    ages, sequences = [], []
    unzip = zlib.decompressobj(wbits=31)
    with subprocess.Popen(['node', '--input-type=module', '-e', PIXEL_SINK, str(CODEC)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as node:
        ready.set()
        with broker.subscribe(2):
            for compressed in gzip_events(broker.events(2, reserved=True, duration=duration, preview=True)):
                event = unzip.decompress(compressed)
                if not event.startswith(b'event: frame\n'):
                    continue
                data = event.splitlines()[1].removeprefix(b'data: ')
                value = json.loads(data)
                sequence = value['sequence']
                sequences.append(sequence)
                ages.append(perf_counter() - born_at[sequence])
                node.stdin.write(data + b'\n')
                node.stdin.flush()
                if pause:
                    sleep(pause)
        stdout, stderr = node.communicate(timeout=10)
        if node.returncode:
            raise RuntimeError(stderr.decode(errors='replace'))
    return dict(delivered=len(sequences), first_sequence=min(sequences), last_sequence=max(sequences),
                p50_age_ms=1000 * percentile(ages, .5), p95_age_ms=1000 * percentile(ages, .95),
                max_age_ms=1000 * max(ages), **json.loads(stdout))


def command_samples(setup, done):
    durations = []
    while not done.is_set():
        command = request_command(command_id=f'{len(durations) + 1:032x}')
        started = perf_counter()
        reply = post(setup, command)
        durations.append(perf_counter() - started)
        if reply.status_code != 200 or reply.json['receipt']['outcome'] != 'QUEUED':
            raise RuntimeError('Synthetic command proxy did not return a queued receipt')
        done.wait(3.)
    assert len(writes(setup)) == len(durations)
    return dict(samples=len(durations), p50_ms=1000 * percentile(durations, .5),
                p95_ms=1000 * percentile(durations, .95))


def measure(case):
    rate, seconds, slow_subscriber, analysis = case
    cpu_started = process_time()
    with pytest.MonkeyPatch.context() as patch, TemporaryDirectory(prefix='pyconlyse-vid2-bench-') as tmp:
        install_network_guard(patch)
        fixture = setup_api.__wrapped__(patch, Path(tmp))
        producer, receiver = socket.socketpair()
        producer.settimeout(4.)
        producer.sendall(b'ELYSE_CAMERA_FEED_1\n')

        def fake_connect(address, timeout):
            assert address == ('127.0.0.1', 19701)
            return receiver

        patch.setattr(api.socket, 'create_connection', fake_connect)
        patch.setattr(api, 'read_camera_channels', lambda: {'local_frame_stream_port': 19701})
        broker = CameraFrameBroker(lambda _: unavailable(), lambda: {}, frame_events=api.subscribe_camera_frames)
        if analysis:
            diagnostics = DiagnosticsService(lambda _: None, UnavailableDiagnosticsStore())
            broker.decorate = diagnostics.observe
        born_at = {}
        source_geometry = (640, 480)
        preview_geometry = (320, 240)
        raw = bytearray([20]) * (source_geometry[0] * source_geometry[1])
        for y in range(220, 260):
            row = y * source_geometry[0] + 300
            raw[row:row + 40] = bytes([190]) * 40
        done = Event()
        xp_received = sent = 0
        try:
            broker.start()
            with ThreadPoolExecutor(max_workers=3) as pool:
                ready = [Event() for _ in range(1 + int(slow_subscriber))]
                clients = [pool.submit(consume, broker, seconds + .6, .125 if slot else 0., born_at, event)
                           for slot, event in enumerate(ready)]
                try:
                    assert all(event.wait(5) for event in ready)
                    begin = perf_counter()
                    command_worker = pool.submit(command_samples, fixture, done)
                    for sequence in range(1, round(seconds * rate) + 1):
                        sleep(max(0., begin + (sequence - 1) / rate - perf_counter()))
                        born_at[sequence] = perf_counter()
                        raw[:2] = sequence.to_bytes(2, 'little')
                        # The synthetic XP grab is received and published in order.
                        xp_received += 1
                        value = camera_value(sequence)
                        width, height = source_geometry
                        value.update(width=width, height=height)
                        value['frame'].update(width=width, height=height,
                            data=base64.b64encode(raw).decode('ascii'))
                        value['age_seconds'] = perf_counter() - born_at[sequence]
                        packet = json.dumps(value, separators=(',', ':')).encode()
                        producer.sendall(struct.pack('!I', len(packet)) + packet)
                        sent += 1
                    sleep(max(0., begin + seconds - perf_counter()))
                finally:
                    done.set()
                commands = command_worker.result(timeout=5)
                subscriber_results = [client.result(timeout=10) for client in clients]
            stats = broker.statistics()
            assert sum(client['delivered'] for client in subscriber_results) == stats['sse_frames']
            assert stats['event_enqueued'] == stats['event_reads'] + stats['event_drops'] + stats['event_errors'] + stats['event_queue_depth']
        finally:
            assert broker.close()
            producer.close()
            receiver.close()
        return dict(rate=rate, duration_seconds=seconds, analysis=analysis, slow_subscriber=slow_subscriber,
                    produced=len(born_at), xp_received=xp_received, everest_sent=sent,
                    source_geometry=source_geometry, preview_geometry=preview_geometry,
                    broker=stats, subscribers=subscriber_results, commands=commands,
                    python_cpu_seconds=process_time() - cpu_started)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=60)
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 600 or not 1 <= args.workers <= 12:
        parser.error('Use 1–600 seconds and 1–12 workers')
    cases = [(rate, args.seconds, slow, analysis) for analysis in (False, True)
             for slow in (False, True) for rate in (10, 15, 25)]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for result in pool.map(measure, cases):
            print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
