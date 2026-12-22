"""Per-coordinator Live dark reference, lamp interlocks and replacement protocol."""

import json

from flask import jsonify

from DeviceServers.instruments.dg645.vd2_timing import uses_flash_lamp
from web.backend.vd2_coordinator_contract import camera_device
from web.backend.vd2_live_od import DisplayBruit, background_key, collect_background


def install_od_background(api, proxy, invalidate_od):
    routes = api.pump_probe_vd2_api
    od_background = None

    def od_background_status(state):
        key = background_key(state)
        details = state.get("live_display", {})
        flash = uses_flash_lamp(state["time_range"])
        # A recording must use its own validated dark reference, even if a Live
        # reference happens to match the optics while the recording is starting.
        if details.get("paired"):
            paired = api._paired_acquisition.preview_bruit()
            if not api._paired_acquisition.status()["active"] or paired is None:
                return None, {"status": "waiting", "can_measure": False}
            return paired, {"status": "ready", "can_measure": False}
        current = od_background
        if current is not None and current.key != key:
            current = None
        can_measure = bool(key and details.get("od") and details.get("available") and state.get("frames")
                           and state.get("values", {}).get("dg_output") == "On"
                           and all(state.get("optics", {}).get(field) == "Open" for field in
                                   ("streak_shutter", "spectrograph_shutter")))
        if current is None:
            stage = ("measure_flash" if flash else "block_light") if can_measure else "waiting"
        else:
            stage = "ready" if current.light_restored else "restore_light"
        return current, {"status": stage, "key": key, "flash": flash, "can_measure": can_measure,
                         "supports_flash_pause_confirmation": True}

    @routes.post("/live/od-background")
    @api._serialized_vd2_mutation
    def live_od_background():
        nonlocal od_background
        if not api.VD2_COORDINATOR_DEVICE:
            return jsonify(success=False, error="VD2 direct camera control is unavailable"), 409
        fields = {"action", "key", "light_blocked", "replace", "allow_flash_pause"}
        payload, rejected = api._mutation_payload(fields)
        if rejected is not None:
            return rejected
        action, expected_key = payload.get("action"), payload.get("key")
        replace, light_blocked = payload.get("replace", False), payload.get("light_blocked", False)
        allow_pause = payload.get("allow_flash_pause", False)
        if (action not in {"measure", "resume"} or not isinstance(expected_key, str)
                or type(replace) is not bool or type(light_blocked) is not bool or type(allow_pause) is not bool):
            return jsonify(success=False, error="Invalid OD background request"), 400
        if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving", "processing"}:
            return jsonify(success=False, error="Finish the recording before measuring an OD background"), 409
        try:
            coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 5000)
            state = json.loads(coordinator.command_inout("GetState"))
            current, info = od_background_status(state)
            details = state.get("live_display", {})
            if not info.get("can_measure") or expected_key != info.get("key") or state["state"] != "RUNNING":
                return jsonify(success=False, error="Start illuminated Live with the current settings first"), 409
            stream = details["stream_id"]
            ccd = proxy(camera_device(state, api.VD2_COORDINATOR_CCD), 5000)
            if action == "resume":
                if current is None or current.light_restored:
                    return jsonify(success=True)
                od_background = DisplayBruit(expected_key, current.image, stream, int(ccd.SweepFrameCount) + 2, True)
            elif current is None or replace:
                flash = info["flash"]
                if not flash and not light_blocked:
                    return jsonify(success=False, error="Block the continuous light before measuring background"), 409
                if flash:
                    from pump_probe_v0_api import v0_uses_dg645

                    lamp = api._flash_lamp
                    if not lamp.target or v0_uses_dg645(api.DG645_DEVICE):
                        return jsonify(success=False, error="Flash lamp control is unavailable for VD2 background"), 409
                    # Check again under the mutation lock in case another operator
                    # activated the lamp after the browser read the preview.
                    lamp_state = lamp.status()
                    lamp_was_on = lamp_state["relay_requested"] is True
                    if lamp_state.get("managed") or lamp_state.get("error"):
                        return jsonify(success=False, error="Check flash lamp status before measuring background"), 409
                    if lamp_state["relay_requested"] is not False and not allow_pause:
                        return jsonify(success=False, code="FLASH_PAUSE_REQUIRED",
                                       error="Confirm a pause for 10 dark frames."), 409
                    blocked = api._approval_or_response(
                        "vd2.live_od.background",
                        [api._target(lamp.target, "BLOCK"), api._target(lamp.target, "ARM")],
                        payload, "vd2.live_od.background", fields,
                    )
                    if blocked is not None:
                        return blocked
                    with lamp.recording() as session:
                        image = collect_background(ccd)
                        session.check(refresh=True)
                else:
                    image = collect_background(ccd)
                fresh = json.loads(coordinator.command_inout("GetState"))
                if background_key(fresh) != expected_key or fresh.get("live_display", {}).get("stream_id") != stream:
                    return jsonify(success=False, error="Camera settings changed while measuring background"), 409
                if flash and lamp_was_on:
                    lamp.set_manual(True)
                od_background = DisplayBruit(expected_key, image, stream, int(ccd.SweepFrameCount) + 2, flash)
            invalidate_od()
            return jsonify(success=True)
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503

    return od_background_status
