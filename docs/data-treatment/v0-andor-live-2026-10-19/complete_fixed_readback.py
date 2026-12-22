"""Read the fixed server after verified SDK warm-up and old-process exit."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import psutil
import tango

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "web/backend").is_dir())
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web/backend"))
from DeviceServers.cameras.andor.v0_orders import config_fingerprint
from pump_probe_v0_commissioning import check_snapshot

OUT = ROOT / "docs/data-treatment/v0-andor-live-2026-10-19"
DEVICE = "manip/CR/ANDOR_CCD1"
SERVER = "DS_ANDOR_CCD/1_ANDOR_CCD1"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def save(name, obj):
    with (OUT / name).open("x", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, allow_nan=False)
        f.write("\n")


def event(operation, **kw):
    row = {"at_utc": stamp(), "operation": operation, **kw}
    with (OUT / "command-log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    print(json.dumps(row), flush=True)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


old = json.loads((OUT / "initialization-report.json").read_text(encoding="utf-8"))
before = {p: sha(p) for p in old["original_file_sha256_before"]}
r = {"schema": "v0-andor-final-idle-readback-v1", "started_at_utc": stamp(), "device": DEVICE,
     "screen_access": False, "acquisition_start_requested": False, "image_read_requested": False,
     "commissioned": False, "fresh_fingerprint_obtained": False,
     "original_file_sha256_before": before, "test_gate": "103 passed, 1 warning; --deny-network"}
try:
    if os.environ.get("TANGO_HOST") != "10.20.30.202:10000":
        raise RuntimeError("Unexpected Tango host")
    if psutil.pid_exists(27840):
        raise RuntimeError("Old camera PID has not exited; no replacement start")
    r["old_process_exit_verified"] = True
    db = tango.Database()
    s = tango.DeviceProxy("tango/admin/everest")
    s.set_timeout_millis(10000)
    running = list(s.command_inout("DevGetRunningServers", True))
    if not any(x.lower() == SERVER.lower() for x in running):
        event("DevStart", phase="request", server=SERVER, context="old PID exit verified")
        try:
            s.command_inout("DevStart", SERVER)
            event("DevStart", phase="response", server=SERVER)
        except tango.DevFailed as exc:
            if not any(getattr(e, "reason", "") == "ALREADY_RUNNING" for e in exc.args):
                raise
            event("DevStart", phase="already_running_health_check_required", server=SERVER)
    deadline = time.monotonic() + 35
    while True:
        info = db.get_device_info(DEVICE)
        if info.exported and int(info.pid) != 27840:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("New Andor process did not export in 35 seconds")
        time.sleep(.5)
    r["server_pid"] = int(info.pid)
    r["fixed_source_sha256"] = sha(ROOT / "DeviceServers/cameras/andor/DS_ANDOR_CCD.py")
    p = tango.DeviceProxy(DEVICE)
    p.set_timeout_millis(60000)
    if list(db.get_device_property(DEVICE, ["start_grabbing_on_init"])["start_grabbing_on_init"]) != ["0"]:
        raise RuntimeError("Automatic acquisition is enabled")
    if bool(p.read_attribute("isgrabbing").value):
        raise RuntimeError("Camera already reports active acquisition")
    event("turn_on", phase="request", device=DEVICE)
    p.command_inout("turn_on")
    event("turn_on", phase="response", device=DEVICE)
    r["state_after_init"] = str(p.state())
    r["isgrabbing_after_init"] = bool(p.read_attribute("isgrabbing").value)
    if r["state_after_init"] != "ON" or r["isgrabbing_after_init"]:
        r["last_error"] = str(p.read_attribute("last_error").value)
        raise RuntimeError("Camera did not reach idle ON")
    event("V0Capabilities", phase="request", device=DEVICE)
    response = p.command_inout("V0Capabilities")
    captured = stamp()
    with (OUT / "V0Capabilities.fixed.response.json").open("xb") as f:
        f.write(response.encode("utf-8"))
    caps = json.loads(response)
    snapshot = {"schema": "v0-andor-capability-snapshot-v1", "device": DEVICE,
                "captured_at_utc": captured, "capabilities": caps}
    save("capabilities.fixed.snapshot.json", snapshot)
    r.update({"captured_at_utc": captured, "configuration_fresh": caps.get("configuration_fresh"),
              "config_fingerprint": caps.get("config_fingerprint"), "acquisition_active": caps.get("acquisition_active"),
              "admission_error": caps.get("admission_error")})
    event("V0Capabilities", phase="response", **{k: r[k] for k in ("config_fingerprint", "configuration_fresh", "acquisition_active", "admission_error")})
    if caps.get("configuration_fresh") is not True:
        raise RuntimeError("No fresh configuration: " + str(caps.get("admission_error")))
    if config_fingerprint(caps["configuration"]) != caps.get("config_fingerprint"):
        raise RuntimeError("Sampling fingerprint failed independent recomputation")
    r["snapshot_validation"] = check_snapshot(snapshot, DEVICE, now=datetime.now(timezone.utc))
    r["camera_model"] = str(p.read_attribute("camera_model_name").value)
    r["camera_serial"] = str(p.read_attribute("camera_serial_number").value)
    r["safety_final"] = json.loads(p.command_inout("GetPowerOffSafety"))
    r["state_final"] = str(p.state())
    r["isgrabbing_final"] = bool(p.read_attribute("isgrabbing").value)
    if caps.get("acquisition_active") is not False or r["isgrabbing_final"] or r["safety_final"]["acquisition_active"]:
        raise RuntimeError("Final idle SDK state was not established")
    r["fresh_fingerprint_obtained"] = True
    r["status"] = "fresh_idle_camera_fingerprint_obtained"
except Exception as exc:
    r["status"] = "blocked"
    r["error"] = str(exc)
    r["error_type"] = type(exc).__name__
    event("failure", error=str(exc))
finally:
    after = {p: sha(p) for p in before}
    r["original_file_sha256_after"] = after
    r["original_RAW_and_DAT_unchanged"] = before == after
    r["finished_at_utc"] = stamp()
    save("final-idle-readback-report.json", r)
    print(json.dumps({"status": r["status"], "fingerprint": r.get("config_fingerprint"),
                      "error": r.get("error"), "report": str(OUT / "final-idle-readback-report.json")}, indent=2), flush=True)
