"""Exercise VD2 and ELYSE preview lifetimes without a camera, sockets or Tango servers.

Run with python -m tools.benchmark_preview_memory from the project root.
"""

import argparse
import base64
import gc
import tracemalloc

import numpy as np
import psutil

from web.backend.acq_camera_broker import CameraFrameBroker
from web.backend.vd2_alignment_readout import AlignmentReadout
from web.backend.vd2_live_od import calculate_display_od
from web.backend.vd2_preview_wire import scale_od


def benchmark(nframes, cycles=1):
    process = psutil.Process()
    rng = np.random.default_rng(42)
    clock = 0.0
    background = np.full((508, 640), 50, dtype=np.float32)
    camera_data = bytes(384 * 288 - 8)

    class SyntheticBroker(CameraFrameBroker):
        def start(self):
            # The loop publishes directly to the real broker and consumes both
            # SSE representations without starting any reader thread.
            pass

    alignment = AlignmentReadout()

    def sample(label):
        gc.collect()
        info = process.memory_info()
        live, peak = tracemalloc.get_traced_memory()
        numbers = (info.rss, getattr(info, "private", None), live, peak)
        print(label, *("n/a" if x is None else f"{x / 2**20:.3f}" for x in numbers),
              len(alignment._frames), len(broker.entries), sep=",", flush=True)
        tracemalloc.reset_peak()

    def frame(index):
        raw = rng.integers(10, 3000, background.shape, dtype=np.uint16)
        alignment.observe(dict(width=640, height=508, calibration={"width": 640, "height": 508},
                               received_at=str(index), stream_state="acquiring"), clock, raw)
        planes = np.array((raw, raw[::-1]), dtype=np.float32)
        pixels = scale_od(calculate_display_od(planes, background, {}), 50)
        if len(pixels) != raw.size:
            raise RuntimeError("Incomplete VD2 preview")
        data = base64.b64encode(index.to_bytes(8, "little") + camera_data).decode("ascii")
        broker.publish(2, dict(available=True, stale=False, age_seconds=0., frame=dict(
            width=384, height=288, channel=2, sequence=index, data=data)))
        for stream in streams:
            if not next(stream).startswith(b"event: frame"):
                raise RuntimeError("Missing ELYSE preview event")

    print("sample,rss_MiB,private_MiB,live_MiB,peak_since_sample_MiB,vd2_frames,elyse_channels")
    tracemalloc.start()
    try:
        for cycle in range(cycles):
            broker = SyntheticBroker(None, None, clock=lambda: clock)
            streams = [broker.events(2, preview=small, duration=nframes + 1) for small in (False, True)]
            sample("start")
            try:
                for index in range(nframes):
                    clock += .12
                    frame(cycle * nframes + index)
                    if index + 1 in (100, nframes) or (index + 1) % 500 == 0:
                        sample(index + 1)
            finally:
                for stream in streams:
                    stream.close()
                alignment.end_stream()
                if cycles > 1:
                    # No camera event for three seconds, but Web is still running.
                    clock += 3.
                    if broker.snapshot(2)["available"]:
                        raise RuntimeError("Stale camera remained available")
                    sample("idle")
                broker.close()
            sample("closed")
            if broker.entries or broker.subscribers or alignment._frames:
                raise RuntimeError("Stream shutdown retained frame history or subscribers")
    finally:
        tracemalloc.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=2000)
    parser.add_argument("--cycles", type=int, default=1, help="Repeat Live, Stop and reconnect in one process")
    args = parser.parse_args()
    if min(args.frames, args.cycles) < 1:
        parser.error("--frames and --cycles must be positive")
    benchmark(args.frames, args.cycles)
