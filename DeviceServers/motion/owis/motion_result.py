"""OWIS command outcomes carried as strings by existing Tango interfaces."""

MOTION_UNCONFIRMED = "PS90 motion unconfirmed"
MOTION_NOT_DISPATCHED = "PS90 motion not dispatched"


def requires_verification(error, is_timeout):
    """Classify a move reply even when Tango or the aggregator wrapped it."""
    message = str(error)
    if MOTION_UNCONFIRMED in message:
        return True
    if MOTION_NOT_DISPATCHED in message:
        return False
    return is_timeout(error)


def write_axis_position(device, axis, position):
    """Tango attribute writes have no return value to carry a command error."""
    result = device.move_axis([axis, position])
    if str(result).strip() not in ("0", "0.0"):
        raise RuntimeError(f"OWIS axis {axis} position write failed: {result}")
