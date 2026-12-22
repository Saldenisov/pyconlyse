"""Complete the approved idle initialization after passive power recovery."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

import tango

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "web/backend").is_dir())
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web/backend"))
from DeviceServers.cameras.andor.v0_orders import config_fingerprint
from pump_probe_v0_commissioning import check_snapshot

OUT = ROOT / "docs/data-treatment/v0-andor-live-2026-10-19"
DEVICE = "manip/CR/ANDOR_CCD1"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def save(name, value):
    with (OUT / name).open("x", encoding="utf-8") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")


def event(operation, **details):
    row = {"at_utc": stamp(), "operation": operation, **details}
    with (OUT / "command-log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    print(json.dumps(row), flush=True)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


previous = json.loads((OUT / "initialization-report.json").read_text(encoding="utf-8"))
before = {p: sha(p) for p in previous["original_file_sha256_before"]}
report = {"schema": "v0-andor-idle-initialization-v1", "started_at_utc": stamp(), "device": DEVICE,
          "authorization": "User approved DevStart, shared UV-vis output 1 ON, turn_on, V0Capabilities; acquisition/image reads excluded.",
          "screen_access": False, "acquisition_start_requested": False, "image_read_requested": False,
          "original_file_sha256_before": before, "fresh_fingerprint_obtained": False, "commissioned": False}
try:
    if os.environ.get("TANGO_HOST") != "10.20.30.202:10000":
        raise RuntimeError("Unexpected Tango host")
    db = tango.Database()
    props = db.get_device_property(DEVICE, ["start_grabbing_on_init"])
    if list(props["start_grabbing_on_init"]) != ["0"]:
        raise RuntimeError("Automatic acquisition has been enabled")
    pdu = tango.DeviceProxy("manip/SD1/PDU_SD1")
    pdu.set_timeout_millis(4000)
    ids = [int(v) for v in pdu.read_attribute("ids").value]
    states = [int(v) for v in pdu.read_attribute("states").value]
    report["PDU_states"] = dict(zip(ids, states))
    if report["PDU_states"].get(1) != 1:
        raise RuntimeError("UV-vis power no longer reads ON")
    camera = tango.DeviceProxy(DEVICE)
    camera.set_timeout_millis(60000)
    report["state_before"] = str(camera.state())
    report["isgrabbing_before"] = bool(camera.read_attribute("isgrabbing").value)
    event("camera_readback", state=report["state_before"], isgrabbing=report["isgrabbing_before"])
    if report["isgrabbing_before"]:
        raise RuntimeError("Camera acquisition is already active")
    if report["state_before"] != "ON":
        event("turn_on", phase="request", device=DEVICE)
        camera.command_inout("turn_on")
        event("turn_on", phase="response", device=DEVICE)
    report["state_after_turn_on"] = str(camera.state())
    report["isgrabbing_after_turn_on"] = bool(camera.read_attribute("isgrabbing").value)
    if report["state_after_turn_on"] != "ON" or report["isgrabbing_after_turn_on"]:
        report["last_error"] = str(camera.read_attribute("last_error").value)
        report["lifecycle_status"] = str(camera.read_attribute("hardware_lifecycle_status").value)
        raise RuntimeError("Camera did not reach idle ON")
    event("V0Capabilities", phase="request", device=DEVICE)
    response = camera.command_inout("V0Capabilities")
    captured = stamp()
    raw = response.encode("utf-8")
    with (OUT / "V0Capabilities.response.json").open("xb") as f:
        f.write(raw)
    caps = json.loads(response)
    snapshot = {"schema": "v0-andor-capability-snapshot-v1", "device": DEVICE,
                "captured_at_utc": captured, "capabilities": caps}
    save("capabilities.snapshot.json", snapshot)
    report["captured_at_utc"] = captured
    report["capability_response_sha256"] = hashlib.sha256(raw).hexdigest()
    report["config_fingerprint"] = caps.get("config_fingerprint")
    report["configuration_fresh"] = caps.get("configuration_fresh")
    report["acquisition_active"] = caps.get("acquisition_active")
    report["admission_error"] = caps.get("admission_error")
    event("V0Capabilities", phase="response", fingerprint=caps.get("config_fingerprint"),
          configuration_fresh=caps.get("configuration_fresh"), acquisition_active=caps.get("acquisition_active"),
          admission_error=caps.get("admission_error"))
    if caps.get("configuration_fresh") is not True:
        raise RuntimeError("No fresh SDK configuration returned: " + str(caps.get("admission_error")))
    calculated = config_fingerprint(caps["configuration"])
    if calculated != caps.get("config_fingerprint"):
        raise RuntimeError("Sampling fingerprint failed independent recomputation")
    report["snapshot_validation"] = check_snapshot(snapshot, DEVICE, now=datetime.now(timezone.utc))
    report["state_final"] = str(camera.state())
    report["isgrabbing_final"] = bool(camera.read_attribute("isgrabbing").value)
    if report["isgrabbing_final"] or caps.get("acquisition_active") is not False:
        raise RuntimeError("Camera idle state not established")
    report["status"] = "fresh_idle_camera_fingerprint_obtained"
    report["fresh_fingerprint_obtained"] = True
except Exception as exc:
    report["status"] = "blocked"
    report["error_type"] = type(exc).__name__
    report["error"] = str(exc)
    event("failure", error=str(exc))
finally:
    after = {p: sha(p) for p in before}
    report["original_file_sha256_after"] = after
    report["original_RAW_and_DAT_unchanged"] = before == after
    report["finished_at_utc"] = stamp()
    save("idle-initialization-report.json", report)
    print(json.dumps({"status": report["status"], "fingerprint": report.get("config_fingerprint"),
                      "error": report.get("error"), "last_error": report.get("last_error"),
                      "report": str(OUT / "idle-initialization-report.json")}, indent=2), flush=True)
