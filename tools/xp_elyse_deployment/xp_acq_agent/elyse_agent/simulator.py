import copy

from .daqmx_backend import AI_TASK_SPECS, DI_TASK_SPECS, BLOCKED_OUTPUT_SPECS
from .errors import HardwareWriteBlocked


class SimulatedBackend(object):
    def __init__(self):
        self.discovery_count = 0

    def discover(self):
        self.discovery_count += 1
        return {
            "driver_version": "SIMULATED",
            "devices": [],
            "read_only": True,
            "tasks_created": 0,
            "discovery_count": self.discovery_count,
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
        raise HardwareWriteBlocked("simulation exposes no mutation command")

