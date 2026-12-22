"""Shared Elysium2 ND filter. The KST101 reports motor counts, not an encoder."""
import math
import time
from pathlib import Path
from xml.etree import ElementTree

SERIAL = "26002115"
PROFILE = "HS ZST6(B)"
# Kinesis HS ZST6(B): 24 steps/rev, 2048 microsteps, 76:1, 0.5 mm pitch.
# Confirmed against Kinesis 0.100, 0.160, 0.170 and 0.200 mm moves.
COUNTS_MM = 24 * 2048 * 76 * 2
BUSY = {"moving_bk", "moving_fw", "jogging_bk", "jogging_fw", "homing", "initializing"}
FAULTS = {"motion_error", "instr_error", "interlock", "overtemp", "volt_supply_fault",
          "commutation_error", "encoder_fault", "overcurrent", "curr_supply_fault", "error"}


def open_motor():
    config = Path("C:/ProgramData/Thorlabs/MotionControl/ThorlabsDeviceConfiguration.xml")
    profile = ElementTree.parse(config).findtext(f".//Device[@Name='{SERIAL}']/SettingsName")
    if profile != PROFILE:
        raise RuntimeError(f"Expected Kinesis profile {PROFILE} for {SERIAL}.")
    from pylablib.devices import Thorlabs
    if not any(str(sn) == SERIAL for sn, _ in Thorlabs.list_kinesis_devices()):
        raise RuntimeError(f"KST101 #{SERIAL} unavailable. Close Kinesis on Elysium2, then reconnect.")
    # pylablib's generic ZST scale is different for this legacy HS drive.
    return Thorlabs.KinesisMotor(SERIAL, scale="step")


class Filter:
    def __init__(self, lower=0., upper=6., factory=open_motor, clock=time.monotonic):
        if not 0 <= lower < upper <= 6:
            raise ValueError("Invalid ZST6(B) travel limits")
        self.lower, self.upper = lower, upper
        self.factory, self.clock = factory, clock
        self.motor = None
        self.target = None
        self.error = "Reconnect KST101."
        self.deadline = 0

    def close(self):
        motor, self.motor = self.motor, None
        self.target = None
        if motor is not None:
            motor.close()

    def connect(self):
        if self.motor is not None and self.read()["moving"]:
            raise RuntimeError("Stop the actuator before reconnecting.")
        self.close()
        try:
            self.motor = self.factory()
            info = self.motor.get_device_info()
            # This unit returns an unset APT serial (also seen in the Kinesis
            # log). D2XX opens by the actual USB serial, never by device index.
            if (info.serial_no not in (int(SERIAL), 0xFFFFFFFF)
                    or info.model_no != "KST101" or info.mod_state != 32
                    or info.hw_ver != 3 or info.nchannels != 1):
                raise RuntimeError("KST101 identity or ZST6 stage mismatch.")
            self.error = ""
            return self.read()
        except Exception as exc:
            self.error = str(exc)
            self.close()
            raise

    def read(self):
        status = dict(serial=SERIAL, min_mm=self.lower, max_mm=self.upper,
                      position_mm=None, counts=None, ready=False, moving=False,
                      target_mm=None, error=self.error)
        if self.motor is None:
            return status
        try:
            flags = set(self.motor.get_status())
            counts = int(self.motor.get_position(scale=False))
        except Exception as exc:
            self.error = f"Readback lost. Check Kinesis before reconnecting. {exc}"
            self.close()
            raise RuntimeError(self.error) from exc
        position = counts / COUNTS_MM
        moving = bool(flags & BUSY)
        if flags & FAULTS:
            self.error = "KST101 fault: " + ", ".join(sorted(flags & FAULTS))
        elif "enabled" not in flags:
            self.error = "KST101 is disabled. Check the controller."
        elif not self.lower <= position <= self.upper:
            self.error = "Position outside configured travel."
        if self.target is not None:
            if not moving and abs(counts - self.target) <= 1:
                self.target = None
            elif self.clock() >= self.deadline:
                self.target = None
                self.error = "Target was not confirmed. Inspect the actuator."
                if moving:
                    self.motor.stop(sync=False)
            else:
                moving = True
        status.update(counts=counts, position_mm=position, moving=moving,
                      target_mm=None if self.target is None else self.target / COUNTS_MM,
                      ready=not moving and not self.error, error=self.error)
        return status

    def move(self, expected, target):
        if not math.isfinite(target) or not self.lower <= target <= self.upper:
            raise ValueError("Target outside configured travel.")
        status = self.read()
        if not status["ready"]:
            raise RuntimeError(self.error or "ND filter is moving.")
        if expected != status["counts"]:
            raise RuntimeError("Position changed. Check the new readback before moving.")
        steps = round(target * COUNTS_MM)
        if steps == expected:
            return
        self.target = steps
        self.deadline = self.clock() + 35
        try:
            self.motor.move_to(steps, scale=False)
        except Exception:
            self.error = "Move outcome unknown. Check the actuator before reconnecting."
            self.target = None
            raise

    def stop(self):
        if self.motor is None:
            raise RuntimeError("No KST101 connection. Use the local controller.")
        self.motor.stop(sync=False)
        self.target = None

