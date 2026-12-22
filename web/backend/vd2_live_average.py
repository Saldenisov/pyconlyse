"""HPD-TA Live software averaging shared by manual control and return points."""

from dataclasses import dataclass


def valid_average(enabled, frames):
    return type(enabled) is bool and type(frames) is int and 2 <= frames <= 255


def read_average(proxy, readback):
    # RecurFilter2 is the software filter. RecurFilter controls the camera hardware.
    enabled = readback(proxy, "CamParamGet(Live,RecurFilter2)")
    frames = readback(proxy, "CamParamGet(Live,RecurNumber2)")
    if enabled not in {"0", "1"} or not frames.isdigit() or not 2 <= int(frames) <= 255:
        raise RuntimeError("HPD-TA Live rolling-average readback is invalid")
    return {"enabled": enabled == "1", "frames": int(frames)}


@dataclass(frozen=True)
class LiveParameter:
    name: str
    value: str

    @property
    def command(self):
        return f"CamParamSet(Live,{self.name},{self.value})"


def average_plan(settings):
    # Authorize and send the same ordered pair. Verify the count before enabling.
    return (
        LiveParameter("RecurNumber2", str(settings["frames"])),
        LiveParameter("RecurFilter2", str(int(settings["enabled"]))),
    )


def apply_average(proxy, readback, plan, *, restore=False):
    for parameter in plan:
        query = f"CamParamGet(Live,{parameter.name})"
        if restore and readback(proxy, query) == parameter.value:
            continue
        reply = str(proxy.command_inout("ExecuteRaw", parameter.command)).strip()
        if reply.split(",", 2)[:2] != ["0", "CamParamSet"]:
            action = "Cannot restore" if restore else "HPD-TA rejected"
            raise RuntimeError(f"{action} {parameter.name}: {reply}")
        if readback(proxy, query) != parameter.value:
            if restore:
                raise RuntimeError(f"Cannot verify restored {parameter.name}")
            raise RuntimeError(f"Cannot verify Live {parameter.name}; inspect current settings")
