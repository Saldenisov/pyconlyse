"""Read the VD2 WaveSurfer without changing its trigger or its acquisition."""
from datetime import datetime
import json
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import time, monotonic

from DeviceServers.instruments.lecroy.wavesurfer import connect, decode_trace
from utilities.dataio.vd2_photodiode import BASELINE_V, profile_for


def store_waveforms(group, sequence, sample):
    stamp, start, end, c1, c2 = sample
    index = len(group["camera_sequence"]) if "camera_sequence" in group else 0

    def append(key, value):
        if key not in group:
            shape = getattr(value, "shape", ())
            group.create_dataset(key, (0, *shape), maxshape=(None, *shape),
                                 dtype=value.dtype if shape else ("i8" if key == "camera_sequence" else "f8"),
                                 chunks=(1, *shape) if shape else True)
        dataset = group[key]
        if dataset.shape[1:] != getattr(value, "shape", ()):
            raise ValueError("WaveSurfer trace length changed during recording")
        dataset.resize(index + 1, axis=0)
        dataset[index] = value

    for name, trace in (("C1", c1), ("C2", c2)):
        for field, value in (("adc", trace.adc), ("t0_s", trace.t0), ("dt_s", trace.dt),
                             ("gain_v", trace.gain), ("offset_v", trace.offset), ("adc_max", trace.ceiling)):
            append(name + "/" + field, value)
    append("C2/baseline_v", BASELINE_V)
    append("timestamp_s", stamp)
    append("pc_request_time_s", start)
    append("pc_response_time_s", end)
    append("camera_sequence", sequence)


class Waveforms:
    def __init__(self, stack, machine, mode):
        self.scope = stack.enter_context(connect("10.20.30.199", "LCRY0350N10087", timeout=2))
        self.settings = settings = self.scope.settings()
        if (settings["trigger"] != "EDGE,SR,C1,HT,OFF" or settings["mode"] != "NORM"
                or settings["trigger_slope"] != "POS" or settings["trigger_level_v"] != 1.3
                or settings["format"] != "DEF9,BYTE,BIN" or settings["transfer"] != "SP,0,NP,0,FP,0,SN,0"
                or settings["time_div_s"] != 2e-6 or settings["trigger_delay_s"] != -8.52e-6
                or not all(settings["channels"][ch]["enabled"] for ch in ("C1", "C2"))
                or settings["channels"]["C2"]["volts_div"] != .255
                or settings["channels"]["C2"]["offset_v"] != 0):
            raise ValueError("Check WaveSurfer C1 EF trigger, C2 photodiode and 2 us/div VD2 setup")
        try:
            self.profile = profile_for(machine, settings)
        except ValueError:
            if mode == "correct":
                raise
            self.profile = None
        self.queue = Queue(maxsize=64)
        self.stop = Event()
        self.error = None
        self.last = None
        self.thread = Thread(target=self._collect, daemon=True)
        stack.callback(self.close)

    def start(self, recording, mode):
        group = recording.file.create_group("oscilloscope")
        group.attrs.update(settings=json.dumps(self.settings), trigger="C1 DG645 EF rising, 1.3 V",
                           time_formula="time_s=t0_s+index*dt_s", volts_formula="adc*gain_v-offset_v",
                           baseline_source="C2, -15 to -9 us relative to E, 183 flashes on 2026-12-22",
                           clock_note="C1/C2 stamp equality. Use camera timestamps for cadence.")
        if self.profile:
            group["profile_json"] = json.dumps(self.profile)
        recording.metadata.attrs["photodiode_mode"] = mode
        self.group = group
        try:
            self.last = decode_trace(self.scope._query("C2:WF? ALL"), "C2").stamp
        except ValueError as exc:
            if "No recorded trace" not in str(exc):
                raise
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join(3)

    def verify(self):
        self.close()
        if self.error:
            raise self.error
        if self.thread.is_alive() or self.scope.settings() != self.settings:
            raise ValueError("WaveSurfer settings could not be verified after capture")

    def _collect(self):
        try:
            # Discard the buffered pre-run trace. Never use scope wall time for camera matching.
            last = self.last
            while not self.stop.is_set():
                start = time()
                c2 = decode_trace(self.scope._query("C2:WF? ALL"), "C2")
                end = time()
                if last != c2.stamp:
                    c1 = decode_trace(self.scope._query("C1:WF? ALL"), "C1")
                    if c1.stamp == c2.stamp:
                        last = c2.stamp
                        sec, minute, hour, day, month, year = last
                        stamp = datetime(year, month, day, hour, minute).timestamp() + sec
                        self.queue.put_nowait((stamp, start, end, c1, c2))
                self.stop.wait(.006)
        except Full:
            self.error = ValueError("WaveSurfer data queue overflow")
        except Exception as exc:
            self.error = exc

    def match(self, sequence, timestamp_ms, warmup):
        t = timestamp_ms / 1000
        deadline = monotonic() + .25
        while monotonic() < deadline:
            if self.error:
                raise self.error
            try:
                entry = self.queue.get(timeout=.025)
            except Empty:
                continue
            _, start, end, _, _ = entry
            if start < t - .04:
                continue
            if start >= t + .055 or not t - .025 < end < t + .075:
                break
            group = self.group.require_group("warmup") if warmup else self.group
            store_waveforms(group, sequence, entry)
            return
        raise ValueError(f"No synchronized C1/C2 trace for DCAM frame {sequence}. Check the EF connection.")
