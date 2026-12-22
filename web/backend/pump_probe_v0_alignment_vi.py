"""V0 SuperVision fine-step controls, using named VI commands and live readback."""

import math
import time
from uuid import uuid4

import acq_control_api as acq

# Native fine buttons may be in X1 or X10 mode. Only the largest documented
# fine step is allowed here. The code checks the actual setpoint after each click.
AXES = {
    "Phase HF / Laser": (2, 0.0, 180.0, 5.0),
    "Focus": (1, 0.0, 120.0, 1.0),
    "HD (H2)": (5, -5.0, 5.0, 0.1),
    "VD (V2)": (6, -5.0, 5.0, 0.1),
}
OPERATIONS = tuple(f"magnets.direct.{index}.{action}"
                   for index, *_ in AXES.values() for action in ("increase", "decrease"))


def require_operator():
    if not acq._uses_supervision_vi() or acq._supervision_session(acq._supervision_context()) is None:
        raise PermissionError("Sign in with an ELYSE SuperVision operator account to include VI adjustments")


class SupervisionAxisSearch:
    def __init__(self, read, checkpoint):
        self.read = read
        self.checkpoint = checkpoint
        _proxy, view = acq.read_view()
        if view.get("source") != "supervision_vi_command_bridge" or not view.get("commands_enabled"):
            raise ValueError("SuperVision VI commands are unavailable")
        for operation in OPERATIONS:
            capability = view["runtime"]["control"]["capabilities"].get(operation, {})
            if capability.get("enabled") is not True:
                raise ValueError(f"SuperVision VI command unavailable: {operation}")
        self.session = view["runtime"]["session_id"]
        self.values = {name: data["value"] for name, data in read().items()}

    def verified(self):
        self.checkpoint()
        observed = {name: data["value"] for name, data in self.read().items()}
        if observed != self.values:
            raise RuntimeError("SuperVision setpoints changed outside this operation")
        return observed

    def step(self, name, direction):
        self.verified()
        index, low, high, limit = AXES[name]
        previous = self.values[name]
        if not low <= previous + direction * limit <= high:
            raise ValueError(f"{name} cannot be moved in that direction within the configured range")
        _proxy, view = acq.read_view()
        runtime = view["runtime"]
        if view.get("source") != "supervision_vi_command_bridge" or runtime["session_id"] != self.session:
            raise RuntimeError("SuperVision restarted during V0 alignment")
        operation = f"magnets.direct.{index}.{'increase' if direction > 0 else 'decrease'}"
        command = acq.validate_vi_request({
            "command_id": uuid4().hex, "session_id": self.session,
            "expected_revision": runtime["state_revision"], "operation": operation,
            "operator_confirmed": True, "value": None,
        })
        self.checkpoint()
        response = acq.dispatch_authorized_command(command)
        body = response[0] if isinstance(response, tuple) else response
        reply = body.get_json() or {}
        receipt = reply.get("receipt", {})
        if receipt.get("outcome") != "DISPATCHED":
            raise RuntimeError(receipt.get("error") or reply.get("error") or f"{name} command was not verified")
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            self.checkpoint()
            observed = {key: data["value"] for key, data in self.read().items()}
            if any(observed[key] != value for key, value in self.values.items() if key != name):
                raise RuntimeError("Another SuperVision setpoint changed")
            delta = observed[name] - previous
            if abs(delta) > 1e-6:
                if delta * direction <= 0 or abs(delta) > limit + 1e-6:
                    raise RuntimeError(f"{name} changed by an unexpected amount")
                self.values[name] = observed[name]
                return delta
            time.sleep(0.18)
        raise RuntimeError(f"{name} setpoint did not acknowledge the adjustment")

    def restore(self, settings, report):
        if set(settings) != set(AXES):
            raise ValueError("The saved point has incomplete SuperVision settings")
        for name, (_, low, high, _) in AXES.items():
            saved = settings[name]["value"]
            if not math.isfinite(saved) or not low <= saved <= high:
                raise ValueError(f"{name} saved value is outside its confirmed range")
        for name in AXES:
            saved = settings[name]["value"]
            expected_step = 0.0
            for _ in range(12):
                delta = saved - self.values[name]
                if abs(delta) <= 1e-6:
                    break
                if abs(delta) + 1e-6 < expected_step:
                    raise ValueError(f"Set {name} to the saved value {saved:g} using the appropriate step size")
                report(f"Restoring {name}")
                direction = 1 if delta > 0 else -1
                initial = self.values[name]
                expected_step = abs(self.step(name, direction))
                if expected_step > abs(delta) + 1e-6:
                    self.step(name, -direction)
                    if abs(self.values[name] - initial) > 1e-6:
                        raise RuntimeError(f"{name} did not return after testing its fine step")
                    raise ValueError(f"Set {name} to the saved value {saved:g} using a smaller fine step")
            if abs(saved - self.values[name]) > 1e-6:
                raise ValueError(f"{name} did not reach its saved value within 12 fine steps")

    def optimize(self, score, measure, improved, report):
        for name, (_, low, high, max_step) in AXES.items():
            start = self.values[name]
            best_direction = 0
            tested_step = None
            for direction in (1, -1):
                if not low <= start + direction * max_step <= high:
                    continue
                delta = self.step(name, direction)
                trial = measure(score)
                if improved(trial, score):
                    score, best_direction, tested_step = trial, direction, delta
                report(name, self.values[name], delta, trial[0], score[0])
                self.step(name, -direction)
                if abs(self.values[name] - start) > 1e-6:
                    raise RuntimeError(f"{name} did not return to its starting setpoint")
            if best_direction:
                applied_step = self.step(name, best_direction)
                if abs(applied_step - tested_step) > 1e-6:
                    raise RuntimeError(f"{name} step mode changed")
        return score
