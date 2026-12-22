"""VD2 flash timing on Everest's WS10, checked against VD2_E_20261222_154200.LSS."""
import math

SERIAL = "LCRY0350N10087"
DEVICE = "manip/scope/WS10"
SERVER = "DS_LeCroy/WS10"
PROFILE = {
    "mode": "NORM", "trigger": "EDGE,SR,C1,HT,OFF", "trigger_slope": "POS",
    "trigger_level_v": 1.3, "time_div_s": 2e-6, "trigger_delay_s": -8.52e-6,
    "format": "DEF9,BYTE,BIN", "transfer": "SP,0,NP,0,FP,0,SN,0",
    "memory": 1000, "sequence": "OFF", "clock": "INT",
}
CHANNELS = {
    "C1": dict(enabled=True, coupling="D50", attenuation=1, volts_div=1., offset_v=-.16),
    "C2": dict(enabled=True, coupling="D1M", attenuation=1, volts_div=.255, offset_v=0.),
    "C3": dict(enabled=False), "C4": dict(enabled=False),
}


def verify_identity(identity):
    if identity.split(",")[:3] != ["LECROY", "WS10", SERIAL]:
        raise ValueError("Unexpected VD2 oscilloscope identity")


def read_profile(scope):
    return dict(scope.settings(), memory=scope.number("MSIZ"),
                sequence=scope.read("SEQ").split(",")[0], clock=scope.read("SCLK"))


def mismatches(settings):
    verify_identity(settings["id"])
    differences = []
    for name in ("C1", "C2", "C3", "C4", None):
        expected = CHANNELS[name] if name else PROFILE
        actual = settings["channels"][name] if name else settings
        for key, value in expected.items():
            current = actual.get(key)
            if isinstance(value, float) and isinstance(current, (float, int)):
                match = math.isclose(current, value, rel_tol=1e-6, abs_tol=1e-15)
            else:
                match = current == value
            if not match:
                label = f"{name}.{key}" if name else key
                differences.append(f"{label} expected {value}, read {current}")
    return differences


def prepare(scope):
    """Use a fixed set of commands. Never execute a panel file or switch input loads."""
    verify_identity(scope.identity)
    current = read_profile(scope)
    for name in ("C1", "C2"):
        for key in ("coupling", "attenuation"):
            if current["channels"][name][key] != CHANNELS[name][key]:
                raise ValueError(f"Check {name} {key} before VD2 preparation. Input settings unchanged.")
    if not mismatches(current):
        return current
    scope.set_mode("STOP")
    try:
        for name, cfg in CHANNELS.items():
            if current["channels"][name]["enabled"] != cfg["enabled"]:
                scope.set_trace(name, "ON" if cfg["enabled"] else "OFF")
        for key, command in (("sequence", "SEQ OFF"), ("clock", "SCLK INT"), ("memory", "MSIZ 1000"),
                             ("format", "CFMT " + PROFILE["format"]), ("transfer", "WFSU " + PROFILE["transfer"])):
            if current[key] != PROFILE[key]:
                scope._send(command)
        scope.set_number("TDIV", PROFILE["time_div_s"])
        scope.set_number("TRDL", PROFILE["trigger_delay_s"])
        for name in ("C1", "C2"):
            scope.set_number("VDIV", CHANNELS[name]["volts_div"], name)
            scope.set_number("OFST", CHANNELS[name]["offset_v"], name)
        scope.set_edge_source("C1")
        scope.set_slope("C1", "POS")
        scope.set_number("TRLV", PROFILE["trigger_level_v"], "C1")
        scope.set_mode("NORM")
        result = read_profile(scope)
        errors = mismatches(result)
        if errors:
            raise RuntimeError("WS10 readback: " + ", ".join(errors))
        return result
    except Exception:
        scope.set_mode("STOP")
        raise
