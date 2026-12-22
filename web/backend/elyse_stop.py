"""Operator-supervised ELYSE stop. One pass, never replay a hardware write."""
import math
import time
from uuid import uuid4

import acq_control_api as acq
from acq_telemetry_api import present_snapshot, read_live_snapshot
import tango_gateway
from vd2_alignment_presets import DEVICE

# SuperVision marche OK / arrêt OK. Pulse-stop EPS[42] overlaps HF status.
STAGES = {
    "relays_ht.stop": (26, 29), "focales.stop": (32, 35),
    "prema.stop": (20, 23), "chauffage.stop": (14, 17),
    "cooling.stop": (2, 5), "modulator.general.stop": (8, 11),
}
STOP_OPERATIONS = ("ht_voltage.decrease", "modulator_impulse.stop", "alimentation_ht.stop",
                   "magnets.zero", *STAGES)
# SuperVision line and control index, keyed by ACQ Consigne. C6[8] (H5 / reserve)
# is monitored only. Neither phase nor the three klystron currents are magnets here.
FOCALE = "C7[5]"
MAGNETS = {
    "C6[0]": "direct.3", "C6[1]": "direct.4", "C6[2]": "direct.5", "C6[3]": "direct.6",
    "C6[4]": "direct.9", "C6[5]": "direct.10", "C6[6]": "deviated.4", "C6[7]": "deviated.5",
    "C6[9]": "deviated.8", "C7[0]": "direct.7", "C7[1]": "direct.8", "C7[3]": "deviated.2",
    "C7[4]": "deviated.3", FOCALE: "direct.1", "C7[6]": "deviated.0", "C7[7]": "deviated.1",
    "C7[8]": "direct.0", "C7[9]": "deviated.6",
}
OPERATIONS = STOP_OPERATIONS + tuple(
    f"magnets.{line}.{action}" for key, line in MAGNETS.items()
    for action in ("decrease_large", "increase_large", "range")
    if key != FOCALE or action != "increase_large"
)
STEPS = (
    "Lower HT to 8 kV · 0.1 kV/s · one correction to 7.9 if needed", "Stop modulator pulses", "Stop HT supply",
    "Zero all iTest currents", "ELYSE · 1 A / Focale 10 A · Alimentation 0 V", "RELAIS HT", "FOCALES", "PREMA",
    "CHAUFFAGE", "Cooling · 5 minutes", "FLUIDES", "GENERAL",
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def experiments_idle():
    import pump_probe_v0_api as v0
    import pump_probe_vd2_api as vd2
    controller = v0._emulator
    with controller._lock:
        require(not controller._running and not controller._real_time
                and controller._tango_stop_event is None and controller._tango_done_event.is_set(),
                "Finish V0 acquisition and Real time first.")
    require(vd2._protocol_hardware_phase() == "idle"
            and vd2._measurement_protocol.status().get("status") not in {"acquiring", "saving"},
            "Finish VD2 acquisition and saving first.")


class Feedback:
    """Check only the banks needed for the shutdown, including publication progress."""
    def __init__(self):
        self.session = None
        self.progress = {}

    def read(self):
        return self.parse(present_snapshot(*read_live_snapshot()))

    def parse(self, payload):
        require(payload["server_state"] == "ON", "EVEREST telemetry unavailable.")
        banks = payload["snapshot"]["publications"]
        now = time.monotonic()

        def fields(name, size, kind, indices):
            row = banks.get(name, {})
            data = row.get("data")
            schema = row.get("lv_type", {})
            if schema.get("type") == "LvVariant":
                schema = schema["contained_type"]
            error = row.get("error", {})
            seq = row.get("sequence")
            session = row.get("session_id")
            require(row.get("stale") is False and 0 <= row["age_seconds"] < 2
                    and error.get("status") is False and error.get("code") == 0
                    and isinstance(data, list) and len(data) == size
                    and schema.get("type") == "Cluster" and schema.get("name") == name
                    and len(schema["fields"]) == size and type(seq) is int and seq >= 0
                    and session and session == (self.session or session), f"{name} stale, invalid or restarted.")
            self.session = session
            previous, changed = self.progress.get(name, (seq, now))
            require(seq > previous or (seq == previous and now - changed < 2), f"{name} stalled or reset.")
            self.progress[name] = (seq, now if seq > previous else changed)
            out = {}
            for i in indices:
                v = data[i]
                valid = type(v) is bool if kind == "Boolean" else type(v) in (float, int) and math.isfinite(v)
                require(valid and schema["fields"][i]["type"] == kind, f"Invalid {name} field {i}.")
                out[i] = v
            return out

        eps = fields("EPS", 77, "Boolean", [52, 45, 49, *(i for pair in STAGES.values() for i in pair)])
        ht = fields("C4_IN_DIO96", 64, "Boolean", [48])
        volts = fields("C2NI6071E", 64, "DBL", [7])[7]
        target = fields("C9NI6703", 10, "DBL", [0])[0]
        water = fields("C3_IN_DIO96", 56, "Boolean", [0, 6])
        magnets = {f"C{n}[{i}]": v for n in (6, 7)
                   for i, v in fields(f"C{n}NI6703", 10, "DBL", range(10)).items()
                   if (n, i) != (7, 2)}
        # The standard 0 V event leaves Focale and H5 unchanged.
        return dict(eps=eps, supply_off=ht[48], volts=volts, target=target,
                    magnet_sequences=tuple(self.progress[name][0] for name in ("C6NI6703", "C7NI6703")),
                    water_ok=not any(water.values()), magnets=magnets)


class Hardware:
    def __init__(self):
        self.feedback = Feedback()
        self.session = None
        self.itest = None

    def runtime(self):
        _, view = acq.read_view()
        runtime = view["runtime"]
        require(view["source"] == "supervision_vi_command_bridge" and view["commands_enabled"]
                and runtime["session_id"] == (self.session or runtime["session_id"]),
                "SuperVision VI unavailable or restarted.")
        self.session = runtime["session_id"]
        return runtime

    def preflight(self):
        experiments_idle()
        capabilities = self.runtime()["control"]["capabilities"]
        for op in OPERATIONS:
            require(capabilities.get(op, {}).get("enabled") is True, f"SuperVision unavailable · {op}")
        self.itest = tango_gateway.create_device_proxy(DEVICE)
        self.itest.set_timeout_millis(3000)
        self.itest.set_source(tango_gateway.tango.DevSource.DEV)
        self.currents()

    def send(self, operation, check):
        require(operation in OPERATIONS, "Unsupported stop command.")
        runtime = self.runtime()
        command = acq.validate_vi_request(dict(command_id=uuid4().hex, session_id=self.session,
            expected_revision=runtime["state_revision"], operation=operation, value=None, operator_confirmed=True))
        check()
        result = acq.dispatch_authorized_command(command)
        body = (result[0] if isinstance(result, tuple) else result).get_json()
        require(body.get("receipt", {}).get("outcome") == "DISPATCHED",
                f"{operation} not confirmed. Inspect SuperVision before any further action.")

    def currents(self):
        require(str(self.itest.state()).split(".")[-1] == "ON", "iTest is offline.")
        keys = ["ids", "states", "currents_setpoint", "currents_meas", "current_limits"]
        attrs = self.itest.read_attributes(keys)
        require(len(attrs) == len(keys) and all(not a.has_failed and a.value is not None for a in attrs),
                "Incomplete iTest readback.")
        ids, states, targets, readings, limits = [a.value for a in attrs]
        require(len(ids) == 8 and len(set(ids)) == len(ids) and len(limits) == 2 * len(ids),
                "Invalid iTest slot map.")
        result = {}
        for i, (slot, state, target, reading) in enumerate(zip(ids, states, targets, readings, strict=True)):
            low, high = limits[2*i:2*i+2]
            require(all(math.isfinite(x) for x in (target, reading, low, high))
                    and low <= 0 <= high and low <= target <= high and state in (0, 1)
                    and (state == 1 or abs(target) <= 0.0005), f"Check iTest slot {slot} and its limits.")
            result[int(slot)] = (float(target), float(reading))
        return result

    def write(self, slot, value):
        self.itest.command_inout("set_current", [float(slot), value])


def stopped(s, op):
    on, off = STAGES[op]
    return not s["eps"][on] and s["eps"][off]


def zero_magnets(s):
    return all(abs(v) <= 1e-6 for v in s["magnets"].values())


def ht_off(s):
    # Same 0.1 kV resolution as the SuperVision voltage display.
    return s["supply_off"] and not s["eps"][45] and s["eps"][49] and round(s["volts"], 1) == 0


def itest_zero(rows):
    return bool(rows) and all(abs(a) <= 0.0005 and abs(b) <= 0.01 for a, b in rows.values())


class Sequence:
    def __init__(self, hardware, report, check, confirm, sleep=time.sleep, clock=time.monotonic):
        self.hw, self.report, self.check, self.confirm = hardware, report, check, confirm
        self.sleep, self.clock = sleep, clock
        self.done = []
        self.step = 0

    def read(self):
        self.check()
        s = self.hw.feedback.read()
        if self.step == 1:
            require(not s["supply_off"] and 0 <= s["target"] <= 8.000001 and 0 <= round(s["volts"], 1) <= 8
                    or ht_off(s), "HT changed during pulse stop.")
        if self.step >= 2:
            require(not s["eps"][52], "Modulator pulse status is active.")
        if self.step >= 3:
            require(ht_off(s), "HT OFF or zero voltage no longer confirmed.")
        if self.step >= 5:
            require(zero_magnets(s), "ELYSE magnet setpoints changed.")
        for op in self.done:
            require(stopped(s, op), f"Stop status changed · {op}")
        if self.step < 10:
            require(s["eps"][2] and s["water_ok"], "Check FLUIDES and both 220 V returns.")
        if self.step < 11:
            require(s["eps"][8], "GENERAL is not confirmed on. Inspect SuperVision.")
        return s

    def wait_for(self, test, message, timeout=15):
        end = self.clock() + timeout
        while True:
            s = self.read()
            if test(s):
                return s
            require(self.clock() < end, message)
            self.sleep(0.25)

    def send(self, op):
        self.hw.send(op, self.check)

    def stage(self, index, info=""):
        self.step = index
        self.report(index, info)

    def ramp(self):
        s = self.read()
        if s["supply_off"]:
            require(ht_off(s), "HT supply and voltage disagree.")
            return
        target = s["target"]
        require(0 <= target <= 20 and (target <= 8 or abs(target - round(target, 1)) < 1e-6),
                "HT setpoint cannot reach 8 kV in 0.1 kV steps.")
        while True:
            s = self.read()
            require(not s["supply_off"] and abs(s["target"] - target) < 1e-6,
                    "Unexpected HT change. Check the console.")
            detail = f"HT setpoint {target:.1f} kV · measured {s['volts']:.1f} kV"
            self.report(0, detail)
            if target <= 8.000001:
                # Allow the averaged readback to settle first. Only the specific
                # 8.0 / 8.1 mismatch permits one additional downward click.
                end = self.clock() + 15
                since_high = None
                while True:
                    s = self.read()
                    require(not s["supply_off"] and abs(s["target"] - target) < 1e-6,
                            "Unexpected HT change while waiting for readback.")
                    measured = round(s["volts"], 1)
                    detail = f"HT setpoint {target:.1f} kV · measured {measured:.1f} kV"
                    self.report(0, detail)
                    if 0 <= measured <= 8:
                        return
                    now = self.clock()
                    if measured != 8.1:
                        since_high = None
                    elif since_high is None:
                        since_high = now
                    if now >= end:
                        require(abs(target - 8) < 1e-6 and since_high is not None and now - since_high >= 2,
                                f"{detail}. Measured HT has not reached 8 kV.")
                        break
                    self.sleep(0.25)
                self.report(0, f"{detail} · correcting setpoint to 7.9 kV")
            self.send("ht_voltage.decrease")
            next_allowed = self.clock() + 1
            expected = round(target - 0.1, 1)

            def advanced(sample):
                require(not sample["supply_off"] and min(abs(sample["target"] - v)
                        for v in (target, expected)) < 1e-6, "Unexpected HT step.")
                return abs(sample["target"] - expected) < 1e-6

            self.wait_for(advanced, "HT step not confirmed.", 5)
            target = expected
            self.sleep(max(0, next_allowed - self.clock()))

    def zero_itest(self):
        rows = self.hw.currents()
        known = {slot: row[0] for slot, row in rows.items()}

        def verify(settle=False):
            end = self.clock() + 60
            while True:
                self.read()
                actual = self.hw.currents()
                require(actual.keys() == known.keys() and
                        all(abs(actual[k][0] - v) <= 0.0005 for k, v in known.items()),
                        "iTest slot map or setpoints changed unexpectedly.")
                if not settle or itest_zero(actual):
                    return
                require(self.clock() < end, "iTest readback did not settle.")
                self.sleep(0.2)

        # iTest ramps internally. Submit each zero once, then wait for all channels.
        for slot in known:
            if abs(known[slot]) <= 0.0005:
                continue
            verify()
            self.report(3, f"iTest · slot {slot}")
            self.check()
            self.hw.write(slot, 0.0)
            known[slot] = 0.0
        self.report(3, "Waiting for all iTest currents to reach zero")
        verify(settle=True)

    def zero_elyse(self):
        known = self.read()["magnets"].copy()
        require(known.keys() == MAGNETS.keys() | {"C6[8]"}, "Incomplete ELYSE magnet map.")
        require(abs(known["C6[8]"]) <= 1e-6, "Check H5 / reserve C6[8] at the console before zeroing.")
        for key in MAGNETS:
            limit = 5 if key.startswith("C6") else 16
            low, high = (0, 120) if key == FOCALE else (-limit, limit)
            require(low - 1e-6 <= known[key] <= high + 1e-6, f"{key} setpoint out of range.")

        def verify(sample, changing=None):
            actual = sample["magnets"]
            require(known.keys() == actual.keys() and all(
                abs(actual[k] - v) <= 1e-6 for k, v in known.items() if k != changing
            ), "ELYSE setpoints changed outside zeroing.")
            return actual

        def needs_step(key):
            return abs(known[key]) > (0 if key == FOCALE else 1) + 1e-6

        # Only one VI button per event. Interleave channels and require the
        # corresponding Consigne change before issuing another event.
        started = set()
        while any(needs_step(k) for k in MAGNETS):
            for key, line in MAGNETS.items():
                if not needs_step(key):
                    continue
                before = known[key]
                step = 10 if key == FOCALE else 1
                prefix = f"magnets.{line}."
                label = "Focale" if key == FOCALE else line
                self.report(4, f"{label} · {before:.2f} A → 0 A")
                verify(self.read())
                self.send(prefix + ("decrease_large" if before > 0 else "increase_large"))

                def moved(sample):
                    return abs(verify(sample, key)[key] - before) > 1e-6

                after = self.wait_for(moved, f"{label} step not confirmed.", 5)["magnets"][key]
                # The large arrow has two possible sizes. Focale is clamped at
                # 0 A in the VI. Other channels use native 0 V for the remainder.
                def matches(size):
                    expected = math.copysign(max(0, abs(before) - size), before)
                    return abs(after - expected) <= 1e-6

                small = not matches(step)
                require(not small or (key not in started and matches(step / 10)),
                        f"{label} unexpected step {before:.2f} → {after:.2f} A. Check X1/X10.")
                known[key] = after
                started.add(key)
                if small and needs_step(key) and abs(after) > step / 10 + 1e-6:
                    # The range is a toggle. Never retry. Verify the next arrow.
                    verify(self.read())
                    self.send(prefix + "range")
                    self.sleep(0.2)
                    verify(self.read())
        self.report(4, "Alimentation · Aimant 0 V · checking both lines")
        require(itest_zero(self.hw.currents()), "iTest zero no longer confirmed.")
        sample = self.read()
        verify(sample)
        sequences = sample["magnet_sequences"]
        self.send("magnets.zero")

        def zeroed(sample):
            require(all(abs(v) <= 1e-6 or abs(v - known[k]) <= 1e-6
                        for k, v in sample["magnets"].items()), "Unexpected change after Aimant 0 V.")
            return zero_magnets(sample) and all(new > old for new, old in zip(
                sample["magnet_sequences"], sequences, strict=True))

        self.wait_for(zeroed, "Aimant 0 V dispatched. Check both lines and Focale.")

    def run(self):
        self.hw.preflight()
        initial = self.hw.feedback.read()
        if all(stopped(initial, op) for op in STAGES):
            require(ht_off(initial) and not initial["eps"][52] and zero_magnets(initial)
                    and itest_zero(self.hw.currents()), "Stages off but HT, pulses or magnet zeros are unconfirmed.")
            return "Already stopped according to SuperVision and iTest. No commands sent."
        self.ramp()
        self.stage(1)
        if self.read()["eps"][52]:
            self.send("modulator_impulse.stop")
            self.wait_for(lambda s: not s["eps"][52], "Pulse stop not confirmed by SuperVision.")
        self.confirm("pulses", "Verify locally that modulator pulses have stopped before stopping HT.", self.read)
        self.stage(2)
        s = self.read()
        require(ht_off(s) or (not s["supply_off"] and 0 <= s["target"] <= 8.000001
                and 0 <= round(s["volts"], 1) <= 8),
                "HT changed after pulse stop.")
        if not s["supply_off"]:
            self.send("alimentation_ht.stop")
        self.wait_for(ht_off, "Check supply OFF and measured HT at 0.0 kV.")
        self.stage(3)
        self.zero_itest()
        self.stage(4)
        self.zero_elyse()
        for index, op in zip((5, 6, 7, 8, 10, 11), STAGES, strict=True):
            if op == "cooling.stop":
                self.stage(9)
                end = self.clock() + 300
                while self.clock() < end:
                    self.read()
                    self.report(9, f"{math.ceil(max(0, end - self.clock()))} s remaining")
                    self.sleep(min(1, max(0, end - self.clock())))
                self.confirm("cooling", "Confirm CHAUFFAGE is off and cooling may stop.", self.read)
                self.read()
            self.stage(index)
            s = self.read()
            require(itest_zero(self.hw.currents()),
                    "iTest zero no longer confirmed.")
            if not stopped(s, op):
                self.send(op)
                self.wait_for(lambda v: stopped(v, op), f"SuperVision did not confirm {op}.", 45)
            self.done.append(op)
        self.read()
        return "Sequence complete. Verify final equipment status at the console."

