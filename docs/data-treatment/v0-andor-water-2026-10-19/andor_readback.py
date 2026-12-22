"""Explicitly authorized read-only Tango inventory and one capability request."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

import tango


def stamp():
    return datetime.now(timezone.utc).isoformat()


out = Path(__file__).resolve().parent
device = "manip/CR/ANDOR_CCD1"
trace = {"schema": "v0-andor-read-only-attempt-v1", "started_at_utc": stamp(),
         "tango_host": os.environ["TANGO_HOST"], "device": device,
         "user_authorized_operations": ["command_list_query", "State", "V0Capabilities"],
         "screen_access": False, "acquisition_start_requested": False,
         "camera_parameter_write_requested": False, "operations": []}
try:
    proxy = tango.DeviceProxy(device)
    proxy.set_timeout_millis(4000)
    commands = sorted(c.cmd_name for c in proxy.command_list_query())
    trace["operations"].append({"operation": "command_list_query", "at_utc": stamp(), "commands": commands})
    before = str(proxy.state())
    trace["operations"].append({"operation": "State", "at_utc": stamp(), "value": before})
    if "V0Capabilities" not in commands:
        trace["status"] = "deployed_server_lacks_V0Capabilities"
    else:
        started = stamp()
        response = proxy.command_inout("V0Capabilities")
        captured = stamp()
        if not isinstance(response, str):
            raise ValueError("V0Capabilities did not return its JSON string")
        raw = response.encode("utf-8")
        with (out / "V0Capabilities.response.json").open("xb") as stream:
            stream.write(raw)
        capabilities = json.loads(response)
        snapshot = {"schema": "v0-andor-capability-snapshot-v1", "device": device,
                    "captured_at_utc": captured, "capabilities": capabilities}
        with (out / "capabilities.snapshot.json").open("x", encoding="utf-8") as stream:
            json.dump(snapshot, stream, indent=2, allow_nan=False)
        trace["operations"].append({"operation": "V0Capabilities", "started_at_utc": started,
                                    "received_at_utc": captured, "response_sha256": hashlib.sha256(raw).hexdigest(),
                                    "configuration_fresh": capabilities.get("configuration_fresh"),
                                    "config_fingerprint": capabilities.get("config_fingerprint"),
                                    "admission_error": capabilities.get("admission_error")})
        trace["status"] = "capabilities_received"
    after = str(proxy.state())
    trace["operations"].append({"operation": "State", "at_utc": stamp(), "value": after})
    trace["state_before"] = before
    trace["state_after"] = after
except Exception as exc:
    trace["status"] = "readback_failed"
    trace["error_type"] = type(exc).__name__
    trace["error"] = str(exc)
trace["finished_at_utc"] = stamp()
with (out / "andor-readback-attempt.json").open("x", encoding="utf-8") as stream:
    json.dump(trace, stream, indent=2, allow_nan=False)
print(json.dumps(trace, indent=2))
