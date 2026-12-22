"""Use the dark midpoint of the VD2 lamp mirror for continuous-lamp Bruit."""

from contextlib import contextmanager
import math
from time import monotonic, sleep

from vd2_measurement_protocol import Vd2ProtocolError


def _at_position(api, position, target):
    return abs(position - target) <= api.ZABER_PRESET_TOLERANCE_MM


def _settled_readback(api, *, wait=True):
    deadline = monotonic() + 30
    while True:
        stage = api._zaber_stage_state()
        if stage.get("error") or stage.get("state") not in {"ON", "MOVING"}:
            raise Vd2ProtocolError(stage.get("error") or "Zaber mirror must be ON")
        if stage["state"] == "ON":
            position, minimum, maximum = (stage.get(key) for key in ("position_mm", "minimum_mm", "maximum_mm"))
            if not all(type(value) in (int, float) and math.isfinite(value) for value in (position, minimum, maximum)):
                raise Vd2ProtocolError("Zaber mirror position or travel is unavailable")
            return position, minimum, maximum
        if not wait:
            raise Vd2ProtocolError("Wait for the Zaber mirror to stop")
        if monotonic() >= deadline:
            raise Vd2ProtocolError("Zaber mirror did not stop within 30 seconds")
        sleep(.2)


def require_continuous_mirror(api):
    position, minimum, maximum = _settled_readback(api, wait=False)
    if not _at_position(api, position, api.ZABER_CONTINUOUS_LAMP_MM):
        raise Vd2ProtocolError("Set the Zaber mirror to Continuous lamp in Delay Lines")
    return position, minimum, maximum


@contextmanager
def darken_continuous_lamp(api, update):
    original, minimum, maximum = require_continuous_mirror(api)
    blocked = (api.ZABER_FLASH_LAMP_MM + api.ZABER_CONTINUOUS_LAMP_MM) / 2
    if not minimum <= blocked <= maximum:
        raise Vd2ProtocolError("The dark mirror position is outside verified Zaber travel")
    lamp = api._flash_lamp.status()
    permit = lamp["relay_requested"]
    if permit is None:
        permit = api._flash_lamp.arduino_status(refresh=True)["relay_requested"]
    if lamp["managed"] or permit is not False or lamp.get("error"):
        raise Vd2ProtocolError("Verify the flash lamp is deactivated before recording Bruit")
    mirror = api.DeviceProxy(api.ZABER_STAGE_DEVICE)
    mirror.set_timeout_millis(3000)
    failure = None
    try:
        update(lamp_step="blocking_light")
        mirror.command_inout("MoveAbsoluteMm", blocked)
        if not _at_position(api, _settled_readback(api)[0], blocked):
            raise Vd2ProtocolError("Zaber did not reach the dark position")
        update(lamp_step=None)
        yield
    except Exception as exc:
        failure = exc
        raise
    finally:
        update(lamp_step="restoring_light")
        try:
            position, minimum, maximum = _settled_readback(api)
            if not _at_position(api, position, original):
                if not minimum <= original <= maximum:
                    raise Vd2ProtocolError("The original position is outside verified Zaber travel")
                mirror.command_inout("MoveAbsoluteMm", original)
                if not _at_position(api, _settled_readback(api)[0], original):
                    raise Vd2ProtocolError("Zaber did not reach the original position")
        except Exception as exc:
            prefix = f"{failure}; " if failure is not None else ""
            raise Vd2ProtocolError(f"{prefix}Could not restore the continuous-lamp mirror: {exc}") from exc
        finally:
            update(lamp_step=None)
