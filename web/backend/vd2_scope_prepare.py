"""Run read-only WS10 boot checks alongside VD2. Configure only after optics are ready."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from time import monotonic, time

from DeviceServers.instruments.lecroy.vd2_profile import DEVICE, SERVER, mismatches, verify_identity

BOOT_SECONDS = 180
CHECK_SECONDS = 4
LABEL = "WaveSurfer 10"


def _ready(proxy, deadline, cancel):
    attempted_start = False
    last = "No response"
    while not cancel.is_set() and monotonic() < deadline:
        try:
            scope = proxy(DEVICE, 6500)
            scope.ping()
        except Exception as exc:
            last = str(exc)
            if not attempted_start and not cancel.is_set():
                try:
                    starter = proxy("tango/admin/everest", 4000)
                    running = starter.command_inout("DevGetRunningServers", True)
                    if SERVER.casefold() not in {name.casefold() for name in running}:
                        attempted_start = True
                        if not cancel.is_set():
                            starter.command_inout("DevStart", SERVER)
                except Exception as start_error:
                    last = str(start_error)
        else:
            try:
                identity = scope.command_inout("Reconnect")
            except Exception as exc:
                last = str(exc)
            else:
                verify_identity(identity)
                return
        cancel.wait(max(0, min(CHECK_SECONDS, deadline - monotonic())))
    raise TimeoutError("Check power and Ethernet at 10.20.30.199. " + last[:140])


def initialize_with_scope(api, proxy, steps, arguments):
    deadline = monotonic() + BOOT_SECONDS
    cancel = Event()
    api._progress(steps, "Switch on WaveSurfer 10 now. Checking Tango alongside VD2.", stage=0)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="vd2-ws10") as worker:
        ready = worker.submit(_ready, proxy, deadline, cancel)
        try:
            result = api._initialize_equipment(steps, **arguments)
            try:
                if not ready.done():
                    api._progress(steps, "Waiting for WaveSurfer 10 to boot. Check power and Ethernet.",
                                  stage=2, wait_until=time() + max(0, deadline - monotonic()))
                ready.result()
                api._progress(steps, "Verifying WaveSurfer 10 · C1 trigger and C2 photodiode", stage=2)
                scope = proxy(DEVICE, 20000)
                settings = json.loads(scope.command_inout("PrepareVD2"))
                errors = mismatches(settings)
                if errors:
                    raise RuntimeError(", ".join(errors))
            except Exception as exc:
                detail = " ".join(str(exc).split())[:250]
                warning = f"WaveSurfer 10 not verified. Auto will check again at recording. {detail}"
                steps.append({"step": LABEL, "status": "unverified", "detail": warning})
                return {**result, "steps": steps, "wavesurfer_ready": False,
                        "warnings": [*result.get("warnings", []), warning]}
            steps.append({"step": LABEL, "status": "verified C1 rising 1.3 V, C2 255 mV/div, 2 us/div, NORM"})
            return {**result, "steps": steps, "wavesurfer_ready": True,
                    "message": "VD2 prepared. WaveSurfer 10 verified for photodiode recording."}
        finally:
            cancel.set()
