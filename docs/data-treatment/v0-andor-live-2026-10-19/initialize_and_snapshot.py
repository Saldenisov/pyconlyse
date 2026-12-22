"""User-authorized Andor initialization; never starts acquisition or reads image."""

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

DEVICE = "manip/CR/ANDOR_CCD1"
SERVER = "DS_ANDOR_CCD/1_ANDOR_CCD1"
STARTER = "tango/admin/everest"
OUT = ROOT / "docs/data-treatment/v0-andor-live-2026-10-19"
OUT.mkdir(exist_ok=False)


def stamp():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(name, value):
    with (OUT / name).open("x", encoding="utf-8") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")


def event(operation, **details):
    item = {"at_utc": stamp(), "operation": operation, **details}
    with (OUT / "command-log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    print(json.dumps(item), flush=True)
    return item


ALLOWED = {"turn_on", "V0Capabilities", "State"}


def command(proxy, name):
    if name not in ALLOWED:
        raise ValueError("Command outside the approved initialization/readback scope")
    event(name, phase="request", device=DEVICE)
    value = proxy.command_inout(name)
    event(name, phase="response", device=DEVICE, response_type=type(value).__name__)
    return value


def read(proxy, name):
    if name not in {"isgrabbing", "last_error", "hardware_lifecycle_status", "orders_dict"}:
        raise ValueError("Attribute outside the approved passive readback scope")
    value = proxy.read_attribute(name).value
    event("read_attribute", attribute=name, value=str(value))
    return value


report = {"schema": "v0-andor-authorized-init-snapshot-v1", "started_at_utc": stamp(),
          "tango_host": os.environ.get("TANGO_HOST"), "device": DEVICE, "server": SERVER,
          "authorization": "User explicitly approved DevStart and turn_on without acquisition or image reads.",
          "screen_access": False, "acquisition_start_requested": False, "image_read_requested": False,
          "PDU_write_requested": False, "stage_or_DG645_command_requested": False,
          "commissioned": False, "fresh_fingerprint_obtained": False}
originals = json.loads((ROOT / "docs/data-treatment/v0-andor-bg-check-2026-10-19/archive-discovery/report.json").read_text(encoding="utf-8"))
source_paths = [a[k]["path"] for a in originals["selected_archives"] for k in ("archive", "stored_DAT")]
before = {path: digest(path) for path in source_paths}
report["original_file_sha256_before"] = before
report["implementation_sources"] = [{"path": str(ROOT / p), "sha256": digest(ROOT / p)} for p in (
    "DeviceServers/cameras/andor/DS_ANDOR_CCD.py", "DeviceServers/cameras/andor/v0_orders.py",
    "DeviceServers/base/camera.py", "DeviceServers/base/general.py")]
save("authorization-scope.json", report)

try:
    if os.environ.get("TANGO_HOST") != "10.20.30.202:10000":
        raise RuntimeError("TANGO_HOST changed since the approved target audit")
    db = tango.Database()
    props = {k: list(v) for k, v in db.get_device_property(DEVICE, [
        "start_grabbing_on_init", "power_dependency_auto_turn_on", "polled_attr", "polled_cmd"]).items()}
    save("startup-properties.json", props)
    if props["start_grabbing_on_init"] != ["0"] or props["power_dependency_auto_turn_on"] not in ([], ["0"]):
        raise RuntimeError("Automatic acquisition or camera initialization is enabled")
    safe_attrs = {"last_comment", "last_error", "isgrabbing", "orders_dict", "process_started_at_utc",
                  "initialization_started_at_utc", "initialization_completed_at_utc", "initialization_duration_ms",
                  "last_error_at_utc", "error_count", "last_state_change_at_utc", "hardware_connection_state",
                  "initialization_state", "hardware_lifecycle_status"}
    for key in ("polled_attr", "polled_cmd"):
        if len(props[key]) % 2:
            raise RuntimeError("Malformed polling configuration")
    if set(props["polled_attr"][::2]) - safe_attrs or set(props["polled_cmd"][::2]) - {"get_controller_status"}:
        raise RuntimeError("Unexpected automatic camera reads/commands")
    expected_devices = {"dserver/ds_andor_ccd/1_andor_ccd1", DEVICE.lower()}
    classes = list(db.get_device_class_list(SERVER))
    if set(x.lower() for x in classes[::2]) != expected_devices:
        raise RuntimeError("Server contains devices outside the approved camera scope")

    exported = bool(db.import_device(DEVICE).exported)
    report["server_was_exported"] = exported
    if not exported:
        starter = tango.DeviceProxy(STARTER)
        starter.set_timeout_millis(10000)
        event("DevStart", phase="request", device=STARTER, server=SERVER)
        try:
            starter.command_inout("DevStart", SERVER)
            event("DevStart", phase="response", server=SERVER)
        except Exception as exc:
            # A timed-out start may still complete. Observe the registry; do not
            # repeat a lifecycle command with an unknown outcome.
            event("DevStart", phase="uncertain_response", error=str(exc))
        deadline = time.monotonic() + 35
        while not bool(db.import_device(DEVICE).exported):
            if time.monotonic() >= deadline:
                raise RuntimeError("Andor server was not exported within 35 seconds after its single start request")
            time.sleep(.5)
    event("device_exported", value=True)
    proxy = tango.DeviceProxy(DEVICE)
    proxy.set_timeout_millis(15000)
    available = sorted(c.cmd_name for c in proxy.command_list_query())
    save("available-commands.json", available)
    if not {"turn_on", "V0Capabilities"}.issubset(available):
        raise RuntimeError("The running server does not expose turn_on and V0Capabilities")
    state = str(command(proxy, "State"))
    report["state_before_turn_on"] = state
    if bool(read(proxy, "isgrabbing")):
        raise RuntimeError("Acquisition is already active; no acquisition-control command will be issued")
    if state not in {"ON", "OFF", "STANDBY", "FAULT", "INIT"}:
        raise RuntimeError("Unexpected camera state before initialization: " + state)
    if state != "ON":
        command(proxy, "turn_on")
    state = str(command(proxy, "State"))
    report["state_after_turn_on"] = state
    report["isgrabbing_after_turn_on"] = bool(read(proxy, "isgrabbing"))
    if report["isgrabbing_after_turn_on"]:
        raise RuntimeError("Unexpected active acquisition reported after initialization")
    if state != "ON":
        report["last_error"] = str(read(proxy, "last_error"))
        report["hardware_lifecycle_status"] = str(read(proxy, "hardware_lifecycle_status"))
        raise RuntimeError("Camera initialization did not reach ON: " + state)
    response = command(proxy, "V0Capabilities")
    captured = stamp()
    if not isinstance(response, str):
        raise RuntimeError("V0Capabilities did not return its JSON string")
    with (OUT / "V0Capabilities.response.json").open("xb") as f:
        f.write(response.encode("utf-8"))
    caps = json.loads(response)
    snapshot = {"schema": "v0-andor-capability-snapshot-v1", "device": DEVICE,
                "captured_at_utc": captured, "capabilities": caps}
    save("capabilities.snapshot.json", snapshot)
    report["capability_response_sha256"] = hashlib.sha256(response.encode("utf-8")).hexdigest()
    report["configuration_fresh"] = caps.get("configuration_fresh")
    report["acquisition_active"] = caps.get("acquisition_active")
    report["admission_error"] = caps.get("admission_error")
    report["config_fingerprint"] = caps.get("config_fingerprint")
    if caps.get("configuration_fresh") is not True:
        raise RuntimeError("The server returned no fresh SDK configuration: " + str(caps.get("admission_error")))
    actual = config_fingerprint(caps["configuration"])
    if caps.get("config_fingerprint") != actual:
        raise RuntimeError("Capability fingerprint disagrees with the returned sampling configuration")
    report["snapshot_validation"] = check_snapshot(snapshot, DEVICE, now=datetime.now(timezone.utc))
    report["isgrabbing_final"] = bool(read(proxy, "isgrabbing"))
    report["state_final"] = str(command(proxy, "State"))
    if caps.get("acquisition_active") is not False or report["isgrabbing_final"]:
        raise RuntimeError("Snapshot cannot establish an idle camera")
    report["status"] = "fresh_idle_camera_fingerprint_obtained"
    report["fresh_fingerprint_obtained"] = True
except Exception as exc:
    report["status"] = "blocked"
    report["error_type"] = type(exc).__name__
    report["error"] = str(exc)
    event("failure", error=str(exc))
finally:
    after = {path: digest(path) for path in source_paths}
    report["original_file_sha256_after"] = after
    report["original_RAW_and_DAT_unchanged"] = before == after
    report["finished_at_utc"] = stamp()
    save("initialization-report.json", report)
    print(json.dumps({"status": report["status"], "report": str(OUT / "initialization-report.json"),
                      "fingerprint": report.get("config_fingerprint"), "error": report.get("error"),
                      "original_RAW_and_DAT_unchanged": before == after}, indent=2), flush=True)
