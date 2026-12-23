"""Direct Tango preparation and shutdown shared by foreground and background requests."""

from dataclasses import dataclass

from DeviceServers.control.vd2_lamp_gate.usb_gate import LampGateError
from web.backend.vd2_coordinator_contract import camera_backend


@dataclass(frozen=True)
class LifecycleRequest:
    prepare: bool
    mode: str
    camera: str
    explicit_camera: bool
    with_scope: bool

    @classmethod
    def parse(cls, prepare, payload, fields):
        mode = payload.get("restore_mode", "default")
        requested = payload.get("camera_backend", "dcam")
        with_scope = payload.get("prepare_scope", False)
        if not isinstance(with_scope, bool) or (with_scope and (not prepare or mode == "dark")):
            raise ValueError("WaveSurfer is only available for standard VD2 or Alignment")
        if requested not in ("dcam", "lima") or (requested == "lima" and mode != "dark"):
            raise ValueError("Choose DCAM or use LIMA with Dark checkout")
        if set(payload) - fields or mode not in ("default", "alignment", "dark") or payload.get("restore_id") is not None:
            raise ValueError("Choose Standard preparation or the direct 1 us Alignment setup")
        return cls(prepare, mode, requested, "camera_backend" in payload, with_scope)

    def intent(self):
        if not self.prepare:
            return None
        intent = {"restore_mode": self.mode, "camera_backend": self.camera}
        if self.with_scope:
            intent["prepare_scope"] = True
        return intent


def _select_camera(api, coordinator, status, steps, options):
    requested = options.camera
    if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving", "processing"}:
        raise RuntimeError("Stop the VD2 measurement before Prepare")
    initial = status(coordinator)
    state = initial["coordinator"]
    current = camera_backend(state)
    if current != requested and not options.explicit_camera:
        raise RuntimeError("Confirm the selected VD2 camera server before preparation")
    if current != requested or (requested == "lima" and not state["prepared"]):
        if "camera_switchable" not in state:
            raise RuntimeError("Update the VD2 coordinator to select LIMA")
        if state["camera_switchable"] is not True:
            raise RuntimeError("Unprepare VD2 before changing the camera server")
        actual = coordinator.command_inout("SetCameraBackend", requested)
        initial = status(coordinator)
        if actual != requested or camera_backend(initial["coordinator"]) != requested:
            raise RuntimeError("VD2 did not confirm the requested camera server")
    steps.append({"step": "VD2 camera server", "status": requested.upper()})
    return initial


def run_lifecycle(api, proxy, status, clear_preview, steps, options):
    """Preserve the device ownership checks before either equipment callback."""
    from pump_probe_v0_api import v0_uses_dg645
    from v0_experiment_shutdown import SD1, power_snapshot

    prepare = options.prepare
    coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 85000)
    if prepare:
        initial = _select_camera(api, coordinator, status, steps, options)
    with api._preview_lock:
        clear_preview()

    flash_lamp = getattr(api, "_flash_lamp", None)
    if flash_lamp:
        try:
            flash_lamp.release_manual()
        except LampGateError as exc:
            if prepare:
                raise
            steps.append({"step": "VD2 flash lamp", "status": str(exc)})

    v0_ids, v0_states = power_snapshot(proxy(SD1, 3000))
    if v0_uses_dg645(api.DG645_DEVICE) or dict(zip(v0_ids, v0_states)).get(1) != 0:
        raise RuntimeError("V0 is using DG645 or its detector is still powered; shared DG645 retained.")

    if not prepare:
        def stop_optics():
            coordinator.command_inout("Unprepare")
            clear_preview(stopped=True)
            steps.append({"step": "Direct Tango optical shutdown", "status": "CCD released; streak head parked; DG645 in standby"})

        result = api._shutdown_equipment(steps, shutdown_optics=stop_optics)
        return {**result, "readout_backend": "tango"}

    return _prepare(api, proxy, status, coordinator, initial, steps, options)


def _prepare(api, proxy, status, coordinator, initial, steps, options):
    mode, requested, with_scope = options.mode, options.camera, options.with_scope

    def close_shutters():
        api._progress(steps, "Closing both shutters before preparation")
        for command in ("SetStreakShutter", "SetSpectrographShutter"):
            if coordinator.command_inout(command, "Closed") != "Closed":
                raise RuntimeError("VD2 did not confirm both shutters closed; preparation stopped")
        steps.append({"step": "VD2 shutters", "status": "both verified Closed"})

    def focus_camera():
        api._progress(steps, "Switching the streak camera to Focus")
        if coordinator.command_inout("SetStreakMode", "Focus") != "Focus":
            raise RuntimeError("VD2 did not confirm Focus; preparation stopped")
        steps.append({"step": "Streak camera mode", "status": "verified Focus"})

    if initial["acquisition_status"] == "busy":
        if initial["coordinator"].get("phase") not in {"live", "waiting_for_trigger"}:
            raise RuntimeError("Stop the VD2 measurement before Prepare")
        api._progress(steps, "Stopping Live before preparation")
        coordinator.command_inout("StopLive")
        stopped = status(coordinator)
        if stopped["state"] != "ON" or stopped["acquisition_status"] != "idle":
            raise RuntimeError("VD2 Live did not confirm stopped; preparation stopped")
        close_shutters()
        focus_camera()

    def prepare_optics():
        kymera = proxy(api.KYMERA_DEVICE, 10000)
        shutter = api.tango_optics.prepare_direct_shutter(kymera)
        steps.append({"step": "Kymera shutter", "status": f"verified {shutter}"})
        close_shutters()
        if requested == "lima":
            coordinator.command_inout("PrepareLimaDarkCheckout")
        elif mode == "dark":
            coordinator.command_inout("PrepareDarkCheckout")
        else:
            coordinator.command_inout("PrepareStandard")
        if mode == "alignment":
            coordinator.command_inout("SetTimeRange", "1 us")
        focus_camera()
        result = status(coordinator)
        if (camera_backend(result["coordinator"]) != requested
                or (requested == "lima" and not result["coordinator"].get("dark_checkout"))):
            raise RuntimeError("VD2 camera server or dark checkout did not verify")
        if result["state"] != "ON" or not result["coordinator"]["prepared"]:
            raise RuntimeError("Direct Tango optics did not confirm preparation")
        if (result["values"].get("streak_mode") != "Focus"
                or any(result["values"].get(name) != "Closed"
                       for name in ("streak_shutter", "spectrograph_shutter"))):
            raise RuntimeError("VD2 preparation did not verify Focus with both shutters closed")
        steps.append({"step": "Direct Tango optics", "status": "prepared; DG645 in standby"})
        return result

    arguments = {"prepare_optics": prepare_optics,
                 "restore_direct_clock": not initial["coordinator"]["prepared"]}
    if mode == "dark":
        arguments["dark_checkout"] = True
    if with_scope:
        from web.backend.vd2_scope_prepare import initialize_with_scope
        result = initialize_with_scope(api, proxy, steps, arguments)
    else:
        result = api._initialize_equipment(steps, **arguments)
    if mode == "alignment":
        result["restored"] = {"ui": {"tab": "alignment"}}
    return {**result, "readout_backend": "tango", "camera_backend": requested}
