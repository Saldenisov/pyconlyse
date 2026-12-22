"""Safely reload the tested optional-getter fix and read an idle fingerprint."""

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
SERVER = "DS_ANDOR_CCD/1_ANDOR_CCD1"
PID = 27840


def stamp():
    return datetime.now(timezone.utc).isoformat()


def save(name, value):
    with (OUT / name).open("x", encoding="utf-8") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")


def event(operation, **data):
    row = {"at_utc": stamp(), "operation": operation, **data}
    with (OUT / "command-log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    print(json.dumps(row), flush=True)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


report = {"schema": "v0-andor-fixed-idle-snapshot-v1", "started_at_utc": stamp(), "device": DEVICE,
          "screen_access": False, "acquisition_start_requested": False, "image_read_requested": False,
          "PDU_power_cycled": False, "commissioned": False, "fresh_fingerprint_obtained": False,
          "test_gate": "103 passed, 1 warning; --deny-network",
          "test_log": str(ROOT / ".tmp/v0-andor-live-20261019/optional-getter-tests.txt")}
previous = json.loads((OUT / "initialization-report.json").read_text(encoding="utf-8"))
before = {p: sha(p) for p in previous["original_file_sha256_before"]}
report["original_file_sha256_before"] = before
report["fixed_source_sha256"] = sha(ROOT / "DeviceServers/cameras/andor/DS_ANDOR_CCD.py")
try:
    if os.environ.get("TANGO_HOST") != "10.20.30.202:10000":
        raise RuntimeError("Unexpected Tango host")
    db = tango.Database()
    info = db.get_device_info(DEVICE)
    if int(info.pid) != PID or not info.exported:
        raise RuntimeError("Camera process changed before the approved safe reload")
    camera = tango.DeviceProxy(DEVICE)
    camera.set_timeout_millis(15000)
    deadline = time.monotonic() + 300
    while True:
        safety = json.loads(camera.command_inout("GetPowerOffSafety"))
        event("GetPowerOffSafety", value=safety)
        if safety["cooler_on"] or safety["acquisition_active"]:
            raise RuntimeError("Camera is cooling/acquiring; safe reload is not allowed")
        if safety["temperature_c"] >= 0:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("Warm-up has not reached 0 C within the bounded check; power retained")
        time.sleep(20)
    report["safety_before_release"] = safety
    event("ReleaseAfterWarmup", phase="request")
    report["release_response"] = camera.command_inout("ReleaseAfterWarmup")
    event("ReleaseAfterWarmup", phase="response", value=report["release_response"])
    starter = tango.DeviceProxy("tango/admin/everest")
    starter.set_timeout_millis(10000)
    event("DevStop", phase="request", server=SERVER)
    starter.command_inout("DevStop", SERVER)
    event("DevStop", phase="response", server=SERVER)
    deadline = time.monotonic() + 30
    while True:
        running = [str(s).lower() for s in starter.command_inout("DevGetRunningServers", True)]
        if not any(SERVER.lower() in s for s in running):
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("Starter still reports the old camera process; no forced termination or replacement start")
        time.sleep(.5)
    report["old_server_confirmed_stopped"] = True
    event("DevStart", phase="request", server=SERVER)
    starter.command_inout("DevStart", SERVER)
    event("DevStart", phase="response", server=SERVER)
    deadline = time.monotonic() + 35
    while True:
        info = db.get_device_info(DEVICE)
        if info.exported and int(info.pid) != PID:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("New Andor server did not export within the bounded startup check")
        time.sleep(.5)
    report["new_server_pid"] = int(info.pid)
    camera = tango.DeviceProxy(DEVICE)
    camera.set_timeout_millis(60000)
    props = db.get_device_property(DEVICE, ["start_grabbing_on_init"])
    if list(props["start_grabbing_on_init"]) != ["0"]:
        raise RuntimeError("Automatic acquisition was enabled during reload")
    report["state_before_init"] = str(camera.state())
    if bool(camera.read_attribute("isgrabbing").value):
        raise RuntimeError("New server reports active acquisition")
    event("turn_on", phase="request", device=DEVICE)
    camera.command_inout("turn_on")
    event("turn_on", phase="response", device=DEVICE)
    report["state_after_init"] = str(camera.state())
    report["isgrabbing_after_init"] = bool(camera.read_attribute("isgrabbing").value)
    if report["state_after_init"] != "ON" or report["isgrabbing_after_init"]:
        report["last_error"] = str(camera.read_attribute("last_error").value)
        raise RuntimeError("Camera did not reach idle ON after the fixed server initialization")
    event("V0Capabilities", phase="request", device=DEVICE)
    response = camera.command_inout("V0Capabilities")
    captured = stamp()
    raw = response.encode("utf-8")
    with (OUT / "V0Capabilities.fixed.response.json").open("xb") as f:
        f.write(raw)
    caps = json.loads(response)
    snapshot = {"schema": "v0-andor-capability-snapshot-v1", "device": DEVICE,
                "captured_at_utc": captured, "capabilities": caps}
    save("capabilities.fixed.snapshot.json", snapshot)
    report["captured_at_utc"] = captured
    report["configuration_fresh"] = caps.get("configuration_fresh")
    report["config_fingerprint"] = caps.get("config_fingerprint")
    report["acquisition_active"] = caps.get("acquisition_active")
    report["admission_error"] = caps.get("admission_error")
    event("V0Capabilities", phase="response", fingerprint=caps.get("config_fingerprint"),
          configuration_fresh=caps.get("configuration_fresh"), acquisition_active=caps.get("acquisition_active"),
          admission_error=caps.get("admission_error"))
    if caps.get("configuration_fresh") is not True:
        raise RuntimeError("Fixed server returned no fresh SDK configuration: " + str(caps.get("admission_error")))
    if config_fingerprint(caps["configuration"]) != caps.get("config_fingerprint"):
        raise RuntimeError("Sampling fingerprint did not match independent recomputation")
    report["snapshot_validation"] = check_snapshot(snapshot, DEVICE, now=datetime.now(timezone.utc))
    report["state_final"] = str(camera.state())
    report["isgrabbing_final"] = bool(camera.read_attribute("isgrabbing").value)
    report["camera_model"] = str(camera.read_attribute("camera_model_name").value)
    report["camera_serial"] = str(camera.read_attribute("camera_serial_number").value)
    report["safety_final"] = json.loads(camera.command_inout("GetPowerOffSafety"))
    if (caps.get("acquisition_active") is not False or report["isgrabbing_final"]
            or report["safety_final"]["acquisition_active"]):
        raise RuntimeError("Final idle SDK state was not established")
    report["fresh_fingerprint_obtained"] = True
    report["status"] = "fresh_idle_camera_fingerprint_obtained"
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
    save("fixed-initialization-report.json", report)
    print(json.dumps({"status": report["status"], "fingerprint": report.get("config_fingerprint"),
                      "error": report.get("error"), "report": str(OUT / "fixed-initialization-report.json")}, indent=2), flush=True)
