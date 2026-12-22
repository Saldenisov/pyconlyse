from __future__ import division

import copy
import datetime
import math
import threading
import time

from .daqmx_backend import AI_TASK_SPECS, DI_TASK_SPECS, BLOCKED_OUTPUT_SPECS
from .errors import CommandError, HardwareWriteBlocked


SCENARIOS = ("idle", "beam_ready", "fault")


def _utc_now():
    return datetime.datetime.utcnow().isoformat() + "Z"


def _wave(channel_count, phase, offset, amplitude, channel_phase):
    return [
        round(offset + amplitude * math.sin(phase + index * channel_phase), 9)
        for index in range(channel_count)
    ]


class SimulatedBackend(object):
    """Deterministic, thread-safe model of ACQUISITION.vi data flow."""

    def __init__(self):
        self._lock = threading.RLock()
        self._initialized = False
        self._scenario = "idle"
        self._simulated_seconds = 0.0
        self._last_clock = time.monotonic()
        self._sequence = 0
        self._discovery_count = 0

    def initialize(self):
        with self._lock:
            if not self._initialized:
                self._initialized = True
                self._simulated_seconds = 0.0
                self._last_clock = time.monotonic()
                self._sequence = 0
            return {
                "initialized": True,
                "mode": "simulation",
                "scenario": self._scenario,
                "hardware_tasks_created": 0,
                "hardware_writes": False,
                "channel_counts": {
                    "C1_NI6071E_AI": 64,
                    "C2_NI6071E_AI": 64,
                    "C11_NI6220_AI": 16,
                    "C3_DIO96_DI": 56,
                    "C4_DIO96_DI": 64,
                    "C5_DIO96_DI": 56,
                },
            }

    def discover(self):
        with self._lock:
            self._discovery_count += 1
            return {
                "driver_version": "SIMULATED",
                "devices": [
                    {"name": str(index), "product_type": product}
                    for index, product in (
                        (1, "PCI-6071E"),
                        (2, "PCI-6071E"),
                        (3, "PCI-DIO-96"),
                        (4, "PCI-DIO-96"),
                        (5, "PCI-DIO-96"),
                        (6, "PCI-6703"),
                        (7, "PCI-6703"),
                        (8, "PCI-6703"),
                        (9, "PCI-6703"),
                        (10, "PCI-6602"),
                        (11, "PCI-6220"),
                    )
                ],
                "read_only": True,
                "tasks_created": 0,
                "discovery_count": self._discovery_count,
            }

    def set_scenario(self, name):
        name = str(name)
        if name not in SCENARIOS:
            raise CommandError("unknown simulation scenario: {0}".format(name))
        with self._lock:
            self._scenario = name
            return {"scenario": self._scenario}

    def advance(self, seconds):
        value = float(seconds)
        if not math.isfinite(value) or value < 0.0 or value > 60.0:
            raise CommandError("seconds must be finite and in 0..60")
        with self._lock:
            self._require_initialized()
            self._simulated_seconds += value
            self._last_clock = time.monotonic()
            return self._snapshot_locked()

    def get_snapshot(self):
        with self._lock:
            self._require_initialized()
            now = time.monotonic()
            elapsed = max(0.0, now - self._last_clock)
            self._last_clock = now
            self._simulated_seconds += elapsed
            return self._snapshot_locked()

    def _require_initialized(self):
        if not self._initialized:
            raise CommandError("simulation is not initialized")

    def _snapshot_locked(self):
        self._sequence += 1
        phase = 2.0 * math.pi * (self._simulated_seconds % 10.0) / 10.0
        scenario = self._scenario
        beam_offset = 0.025 if scenario == "beam_ready" else 0.0
        fault_offset = 0.15 if scenario == "fault" else 0.0

        c3 = [False] * 56
        c4 = [False] * 64
        c5 = [False] * 56
        if scenario == "beam_ready":
            for index in (0, 3, 9, 11, 15, 17, 21, 23, 27, 29):
                if index < len(c3):
                    c3[index] = True
            for index in (0, 3, 5, 7, 16):
                c4[index] = True
        if scenario == "fault":
            c5[0] = True
            c5[1] = True

        pressures = {
            "TPG300_1_mbar": 2.0e-7 if scenario != "fault" else 8.0e-4,
            "TPG300_2_mbar": 3.5e-7 if scenario != "fault" else 1.2e-3,
        }
        alarms = []
        if scenario == "fault":
            alarms = ["SIMULATED_VACUUM_FAULT", "SIMULATED_INTERLOCK_OPEN"]

        return {
            "sequence": self._sequence,
            "timestamp_utc": _utc_now(),
            "simulation_time_seconds": round(self._simulated_seconds, 6),
            "scenario": scenario,
            "acquisition_state": "FAULT" if alarms else "READY",
            "analog_inputs": {
                "C1_NI6071E_AI": _wave(64, phase, beam_offset, 0.01, 0.13),
                "C2_NI6071E_AI": _wave(64, phase, fault_offset, 0.02, 0.09),
                "C11_NI6220_AI": _wave(16, phase, beam_offset, 0.005, 0.17),
            },
            "digital_inputs": {
                "C3_DIO96_DI": c3,
                "C4_DIO96_DI": c4,
                "C5_DIO96_DI": c5,
            },
            "environment": pressures,
            "alarms": alarms,
            "hardware_tasks_created": 0,
            "hardware_writes": False,
        }

    def describe_legacy_tasks(self):
        return copy.deepcopy(
            {
                "analog_input": list(AI_TASK_SPECS),
                "digital_input": list(DI_TASK_SPECS),
                "blocked_outputs": BLOCKED_OUTPUT_SPECS,
            }
        )

    def write(self, *args, **kwargs):
        raise HardwareWriteBlocked("simulation exposes no hardware mutation command")

