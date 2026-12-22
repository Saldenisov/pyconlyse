"""Approved UV-vis power output 1 and idle Andor capability snapshot."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import tango

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "web/backend").is_dir())
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web/backend"))
from DeviceServers.cameras.andor.v0_orders import config_fingerprint
from pump_probe_v0_commissioning import check_snapshot

OUT = ROOT / "docs/data-treatment/v0-andor-live-2026-10-19"
DEVICE = "manip/CR/ANDOR_CCD1"
PDU = "manip/SD1/PDU_SD1"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def save(name, obj):
    with (OUT / name).open("x", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, allow_nan=False)
        f.write("\n")


def event(operation, **kwargs):
    row = {"at_utc": stamp(), "operation": operation, **kwargs}
    with (OUT / "command-log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    print(json.dumps(row), flush=True)


def pdu_read(pdu):
    # Existing PDU command performs the HTTP status GET; no power action.
    pdu.command_inout("get_controller_status")
    ids = [int(v) for v in pdu.read_attribute("ids").value]
    states = [int(v) for v in pdu.read_attribute("states").value]
    if len(ids) != len(states) or len(set(ids)) != len(ids) or 1 not in ids:
        raise RuntimeError("Invalid PDU output mapping")
    return dict(zip(ids, states))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


report = {"schema": "v0-andor-powered-init-snapshot-v1", "started_at_utc": stamp(),
          "device": DEVICE, "tango_host": os.environ.get("TANGO_HOST"),
          "authorization": "User explicitly approved UV-vis output 1 shared by CCD/Shamrock, followed by turn_on and V0Capabilities without acquisition.",
          "power_action": {"device": PDU, "output_id": 1, "action": "ON", "other_outputs": "NETIO Action 5 = No Change",
                           "vendor_reference": "https://www.netio-products.com/files/M2M-HTTP-JSON_NETIO-API-protocol_v2-6_.pdf"},
          "screen_access": False, "acquisition_start_requested": False, "image_read_requested": False,
          "stage_or_DG645_command_requested": False, "commissioned": False,
          "fresh_fingerprint_obtained": False}
previous = json.loads((OUT / "initialization-report.json").read_text(encoding="utf-8"))
before = {path: digest(path) for path in previous["original_file_sha256_before"]}
report["original_file_sha256_before"] = before
save("power-authorization-scope.json", report)
try:
    if os.environ.get("TANGO_HOST") != "10.20.30.202:10000":
        raise RuntimeError("Unexpected Tango host")
    db = tango.Database()
    props = {k: list(v) for k, v in db.get_device_property(DEVICE, ["start_grabbing_on_init", "power_dependency_auto_turn_on"]).items()}
    if props["start_grabbing_on_init"] != ["0"] or props["power_dependency_auto_turn_on"] not in ([], ["0"]):
        raise RuntimeError("Automatic acquisition/initialization configuration changed")
    pdu = tango.DeviceProxy(PDU)
    pdu.set_timeout_millis(6000)
    camera = tango.DeviceProxy(DEVICE)
    camera.set_timeout_millis(60000)
    if bool(camera.read_attribute("isgrabbing").value):
        raise RuntimeError("Camera already reports active acquisition")
    states = pdu_read(pdu)
    report["PDU_states_before"] = states
    event("PDU_readback", states=states)
    if states[1] != 1:
        ids = [int(v) for v in pdu.read_attribute("ids").value]
        # The server forwards integer actions unchanged to NETIO. Action 5
        # preserves other outlets even if another client changes their states.
        actions = [1 if output_id == 1 else 5 for output_id in ids]
        event("set_channels_states", phase="request", device=PDU, ids=ids, actions=actions)
        pdu.command_inout("set_channels_states", actions)
        event("set_channels_states", phase="response", device=PDU)
        time.sleep(1)
    after_power = pdu_read(pdu)
    report["PDU_states_after"] = after_power
    event("PDU_readback", states=after_power)
    if after_power.get(1) != 1:
        raise RuntimeError("Approved UV-vis output 1 did not read back ON")
    report["other_PDU_states_unchanged"] = all(after_power.get(k) == value for k, value in states.items() if k != 1)
    event("USB_power_settle", seconds=8)
    time.sleep(8)
    state = str(camera.state())
    report["state_before_turn_on"] = state
    if bool(camera.read_attribute("isgrabbing").value):
        raise RuntimeError("Camera reports active acquisition after power restoration")
    if state != "ON":
        event("turn_on", phase="request", device=DEVICE)
        try:
            camera.command_inout("turn_on")
            event("turn_on", phase="response", device=DEVICE)
        except Exception as exc:
            event("turn_on", phase="uncertain_response", device=DEVICE, error=str(exc))
            # Do not replay a timed-out SDK initialization.
            raise
    report["state_after_turn_on"] = str(camera.state())
    report["isgrabbing_after_turn_on"] = bool(camera.read_attribute("isgrabbing").value)
    event("camera_readback", state=report["state_after_turn_on"], isgrabbing=report["isgrabbing_after_turn_on"])
    if report["state_after_turn_on"] != "ON" or report["isgrabbing_after_turn_on"]:
        report["last_error"] = str(camera.read_attribute("last_error").value)
        report["lifecycle_status"] = str(camera.read_attribute("hardware_lifecycle_status").value)
        raise RuntimeError("Camera did not reach idle ON after initialization")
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
    report["capability_response_sha256"] = hashlib.sha256(raw).hexdigest()
    report["configuration_fresh"] = caps.get("configuration_fresh")
    report["config_fingerprint"] = caps.get("config_fingerprint")
    report["acquisition_active"] = caps.get("acquisition_active")
    report["admission_error"] = caps.get("admission_error")
    event("V0Capabilities", phase="response", configuration_fresh=caps.get("configuration_fresh"),
          fingerprint=caps.get("config_fingerprint"), acquisition_active=caps.get("acquisition_active"),
          admission_error=caps.get("admission_error"))
    if caps.get("configuration_fresh") is not True:
        raise RuntimeError("No fresh SDK configuration returned: " + str(caps.get("admission_error")))
    if config_fingerprint(caps["configuration"]) != caps.get("config_fingerprint"):
        raise RuntimeError("Returned configuration fingerprint failed independent recomputation")
    report["snapshot_validation"] = check_snapshot(snapshot, DEVICE, now=datetime.now(timezone.utc))
    report["state_final"] = str(camera.state())
    report["isgrabbing_final"] = bool(camera.read_attribute("isgrabbing").value)
    if caps.get("acquisition_active") is not False or report["isgrabbing_final"]:
        raise RuntimeError("Camera idle state was not established")
    report["fresh_fingerprint_obtained"] = True
    report["status"] = "fresh_idle_camera_fingerprint_obtained"
except Exception as exc:
    report["status"] = "blocked"
    report["error_type"] = type(exc).__name__
    report["error"] = str(exc)
    event("failure", error=str(exc))
finally:
    after = {path: digest(path) for path in before}
    report["original_file_sha256_after"] = after
    report["original_RAW_and_DAT_unchanged"] = before == after
    report["finished_at_utc"] = stamp()
    save("powered-initialization-report.json", report)
    print(json.dumps({"status": report["status"], "fingerprint": report.get("config_fingerprint"),
                      "error": report.get("error"), "last_error": report.get("last_error"),
                      "report": str(OUT / "powered-initialization-report.json"),
                      "original_RAW_and_DAT_unchanged": before == after}, indent=2), flush=True)
