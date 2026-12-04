"""Opt-in Web lifecycle and Live routes backed by the VD2 Tango coordinator."""

from base64 import b64encode
from contextlib import nullcontext
from datetime import datetime, timezone
from gzip import compress
from io import BytesIO
import json
import math
import struct
from time import monotonic

from flask import Response, jsonify, request
import numpy as np
from PIL import Image

from DeviceServers.control.vd2_lamp_gate.usb_gate import LampGateError
from DeviceServers.instruments.dg645.vd2_timing import uses_flash_lamp


LIVE_COMMANDS = {
    "/command/StartLive": "StartLive",
    "/command/StopAcquisition": "StopLive",
    "/alignment/start": "StartAlignment",
    "/alignment/confirmed-start": "StartAlignmentWithShutters",
    "/command/StartLiveWithShutters": "StartLiveWithShutters",
    "/coordinator/prepare-measurement": "PrepareMeasurement",
    "/command/SaveDg645M9": "SaveDg645M9",
}


def exposure_ms(value):
    return float(str(value).strip().removesuffix(" ms"))


PARAMETERS = {
    "/parameter/measurement_rate": ("SetRate", int),
    "/parameter/alignment_burst": ("SetAlignmentBurst", bool),
    "/parameter/time_range": ("SetTimeRange", str),
    "/parameter/save_timing_profile": ("SaveTimingProfile", str),
    "/parameter/streak_mode": ("SetStreakMode", str),
    "/parameter/live_exposure_time": ("SetLiveExposure", exposure_ms),
    "/parameter/wavelength_nm": ("SetWavelength", float),
    "/parameter/grating_index": ("SetGrating", int),
    "/parameter/mcp_gain": ("SetMcpGain", int),
    "/parameter/streak_shutter": ("SetStreakShutter", str),
    "/parameter/spectrograph_shutter": ("SetSpectrographShutter", str),
    **{f"/parameter/delay_{channel}": ("SetDelay", str, channel) for channel in "abcdefgh"},
}
PREVIEW_HEADER = struct.Struct("<qqHH")
PREVIEW_MEDIA_TYPE = "application/vnd.pyconlyse.vd2-preview"
PREVIEW_PNG_TYPE = "application/vnd.pyconlyse.vd2-preview+png"
PREVIEW_ADJUSTMENTS = {
    "SetWavelength", "SetGrating", "SetSpectrographShutter", "SetMcpGain", "SetDelay", "SetRate",
    "SetStreakShutter", "SetLiveExposure", "SetTimeRange", "SetStreakMode", "SetAlignmentBurst",
}
ADJUSTMENT_CONFLICTS = {
    "Finish the VD2 measurement before adjusting Kymera",
    "Kymera must be ON before adjusting its controls",
    "Cannot read the Kymera shutter. Refresh the instrument status and retry.",
    "Select Open or Closed on the Kymera shutter before changing the optics",
    "Could not confirm the Kymera shutter closed. Check the shutter and retry.",
    "Kymera did not confirm the new setting. Its shutter was left closed.",
    "Kymera moved, but shutter reopening is unverified. Check the shutter.",
    "Kymera settings changed. Live calibration is unavailable. Restart Live to retry.",
    "Finish the VD2 measurement before adjusting II-Gain",
    "Start VD2 Live before adjusting II-Gain",
    "Wait for verified Live settings before adjusting II-Gain",
    "II-Gain is outside the configured VD2 Live range",
    "Finish the VD2 measurement before changing Live settings",
    "Prepare the 1 us VD2 sweep before saving M9",
    "Alignment Burst requires standard VD2 preparation",
    "Start Alignment Live before enabling Burst",
    "Turn DG645 Output off before clearing Burst in standby",
    "VD2 Live is no longer active. Stop Live and retry.",
    "DG645 delay must be between 0 and 2000 seconds",
    "Enter a numerical DG645 delay in seconds",
    "VD2 Live exposure must be between 1 and 25 ms",
    "Set II-Gain to zero before opening the streak shutter",
    "Stop Live before changing the streak camera mode",
    "Choose 5 or 10 Hz",
    "Select Operate before opening the shutters for Live",
    "Stop Focus preview before changing synchronized Live settings",
    "Switch the VD2 flashlamp supply off before dark checkout",
    "Stop VD2 Live or finish the measurement before changing manual DG645 Output",
    "Finish the VD2 measurement before changing manual DG645 Output",
    "Release the retained VD2 devices before changing manual DG645 Output",
    "Manual DG645 Output requires standard VD2 preparation",
    "DG645 is using another trigger source",
    "Turn off DG645 Burst before enabling manual Output",
    "DG645 rate does not match the configured VD2 rate",
}


def adjustment_conflict(exc):
    descriptions = [str(error.desc) for error in exc.args if hasattr(error, "desc")]
    for description in descriptions or [str(exc)]:
        for line in description.splitlines():
            message = line.strip().removeprefix("RuntimeError: ").removeprefix("ValueError: ")
            if message in ADJUSTMENT_CONFLICTS:
                return message
    return None


def install_vd2_coordinator_routes(api):
    routes = api.pump_probe_vd2_api
    cached_preview = None
    cached_preview_response = None
    preview_status = None
    preview_axes = None

    def status(coordinator):
        state = json.loads(coordinator.command_inout("GetState"))
        active = state["state"] == "RUNNING"
        return {
            "success": True,
            "device": api.VD2_COORDINATOR_DEVICE,
            "state": state["state"],
            "status": state["error"],
            "connected": state["state"] != "FAULT",
            "application_running": state["state"] != "FAULT",
            "acquisition_status": "busy" if active else "idle",
            "acquisition_mode": "Live" if active else None,
            "remoteex_status": "busy" if active else "idle",
            "readout_backend": "tango",
            "coordinator": state,
            "values": {
                "time_range": state["time_range"],
                "trigger_rate_hz": state.get("trigger_rate_hz"),
                "streak_mode": "Operate" if active else None,
                "live_exposure_time": "10 ms" if active else None,
                **state.get("optics", {}),
                **state.get("values", {}),
                "grating_options": [
                    {"value": index, "label": f"{index} · Blaze {blaze} nm"}
                    for index, blaze in api.tango_optics.VD2_GRATING_BLAZE_NM.items()
                ],
            },
        }

    def proxy(name, timeout):
        device = api.DeviceProxy(name)
        device.set_timeout_millis(timeout)
        return device

    def operation_in_progress():
        return api._preparation_lock.locked() or api._protocol_hardware_phase() in {"preparing", "saving"}

    def deferred(coordinator_route):
        if coordinator_route == "/preview":
            return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
        response = {"success": True, "readout_backend": "tango", "state_deferred": True}
        if coordinator_route == "/runtime/state":
            return jsonify(success=True, readout_backend="tango", device=response)
        return jsonify(response)

    def preview_response(payload, display):
        nonlocal cached_preview_response
        if request.headers.get("X-VD2-Previous-Frame") == payload["received_at"]:
            return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
        # A plain */* request still gets the original JSON representation.
        media_type = next((mime for mime, quality in request.accept_mimetypes
                           if quality > 0 and mime in (PREVIEW_PNG_TYPE, PREVIEW_MEDIA_TYPE, "application/json")),
                          "application/json")
        gzip = media_type != PREVIEW_PNG_TYPE and request.accept_encodings["gzip"] > 0
        if cached_preview_response is None or cached_preview_response[0] is not payload:
            cached_preview_response = (payload, {})
        variants = cached_preview_response[1]
        data, enc = variants.get((media_type, gzip), (None, None))
        if data is None:
            if media_type == "application/json":
                encoded = b64encode(display).decode("ascii")
                data = jsonify(dict(payload, pixels_b64=encoded)).get_data()
            else:
                metadata = jsonify(payload).get_data()
                if media_type == PREVIEW_PNG_TYPE:
                    image = Image.frombytes("L", (payload["width"], payload["height"]), display)
                    output = BytesIO()
                    image.save(output, format="PNG", compress_level=1)
                    display = output.getvalue()
                data = struct.pack("<I", len(metadata)) + metadata + display
            if gzip:
                zipped = compress(data, compresslevel=1)
                if len(zipped) < len(data):
                    data, enc = zipped, "gzip"
            variants[media_type, gzip] = (data, enc)
        response = Response(data, mimetype=media_type)
        if enc:
            response.headers["Content-Encoding"] = enc
        response.headers["Cache-Control"] = "no-store"
        response.vary.update(("Accept", "Accept-Encoding", "X-VD2-Previous-Frame"))
        return response

    def preview(coordinator):
        nonlocal cached_preview, preview_status, preview_axes
        now = monotonic()
        if not api._preview_lock.acquire(blocking=False):
            cached = cached_preview
            if cached and now - cached[3] < .4:
                return preview_response(cached[1], cached[2])
            return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
        try:
            if preview_status is None or now - preview_status[0] >= .3:
                preview_status = (now, status(coordinator)["coordinator"])
            state = preview_status[1]
            if state["state"] == "FAULT":
                return jsonify(success=False, error=state["error"]), 503
            if state["state"] != "RUNNING":
                api._alignment_readout.unavailable()
                return jsonify(success=True, frame_available=False, stream_state="no_valid_image")
            if state.get("preview_configuration_pending"):
                api._alignment_readout.unavailable()
                return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
            ccd = proxy(api.VD2_COORDINATOR_CCD, 5000)
            encoding, data = ccd.ReadPreviewFrame()
            if encoding == "vd2-idle-v1":
                return jsonify(success=True, frame_available=False, stream_state="no_valid_image")
            if not data:
                return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
            timestamp, stamp, width, height = PREVIEW_HEADER.unpack_from(data)
            if encoding != "vd2-preview-v1" or stamp < 0 or timestamp < 0 or not width or not height:
                raise RuntimeError("Invalid synchronized DCAM frame or metadata")
            image = np.frombuffer(data, dtype="<u2", offset=PREVIEW_HEADER.size).reshape(height, width)
            identity = (stamp, timestamp)
            if cached_preview is not None and cached_preview[0] == identity:
                return preview_response(cached_preview[1], cached_preview[2])
            low, high = int(image.min()), int(image.max())
            if low == high:
                display = bytes(image.size)
            else:
                display = ((image - low) * (255.0 / (high - low))).astype(np.uint8).tobytes()
            payload = {
                "success": True, "frame_available": True, "stream_state": "acquiring",
                "width": image.shape[1], "height": image.shape[0], "data_type": "DCAM",
                "display_rescaled": True,
                "minimum": 0, "maximum": 255 if high > low else 0, "frame_stamp": stamp,
                "peak_counts": high, "camera_timestamp_us": timestamp,
                "received_at": datetime.now(timezone.utc).isoformat(),
            }
            configuration = state.get("preview_configuration")
            if configuration and (preview_axes is None or preview_axes[0] != configuration):
                try:
                    from vd2_direct_recording import recording_axes, reference_calibration_key
                    axes = recording_axes(configuration)
                    _, (wavelengths, spectral_id, columns), delays, time_profile = axes
                    key = api.alignment_calibration_key(configuration, width, height)
                    preview_axes = (configuration, {
                        "calibration_key": key, "intensity_key": key, "measurement_key": key,
                        "calibration": {"width": width, "height": height, "wavelengths": wavelengths,
                                        "timedelays": delays.tolist(), "time_unit": time_profile["unit"],
                                        "wavelength_unit": "nm", "source": "direct_tango",
                                        "center_wavelength_nm": configuration["optics"].get("wavelength_nm"),
                                        "spectral_calibration": [spectral_id, columns], "calibration_key": key,
                                        "reference_calibration_key": reference_calibration_key(axes, configuration)},
                    })
                except (KeyError, ValueError, RuntimeError) as exc:
                    preview_axes = (configuration, {"calibration_error": str(exc)})
            if configuration and preview_axes:
                payload.update(preview_axes[1])
                if "calibration" in payload:
                    api._alignment_readout.observe(payload, now, image)
                else:
                    api._alignment_readout.unavailable()
            cached_preview = (identity, payload, display, now)
            return preview_response(payload, display)
        finally:
            api._preview_lock.release()

    @api._serialized_vd2_mutation
    def mutate(command, converter=None, channel=None):
        nonlocal cached_preview, preview_status
        if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving"}:
            return jsonify(success=False, error="A VD2 measurement owns the optics and trigger"), 409
        fields = set() if converter is None else {"value"}
        if command == "SetTimeRange":
            fields.add("deactivate_flash")
        payload, rejected = api._mutation_payload(fields)
        if rejected is not None:
            return rejected
        flash_lamp = getattr(api, "_flash_lamp", None)
        try:
            if converter is None:
                args = []
            else:
                raw_value = payload.get("value")
                if converter is bool:
                    if type(raw_value) is not bool:
                        raise ValueError("Choose value true or false")
                elif raw_value is None or isinstance(raw_value, bool):
                    raise ValueError("A parameter value is required")
                if converter is int and not (type(raw_value) is int or
                                             isinstance(raw_value, str) and raw_value.isdecimal()):
                    raise ValueError("An integer parameter value is required")
                args = [converter(raw_value)]
                if channel is not None:
                    args = [[channel, args[0]]]
            confirm_flash_off = payload.get("deactivate_flash", False)
            if type(confirm_flash_off) is not bool:
                raise ValueError("deactivate_flash must be true or false")
            continuous = command == "SetTimeRange" and not uses_flash_lamp(args[0])
            block_flash = bool(continuous and flash_lamp is not None and flash_lamp.target)
            if confirm_flash_off and not block_flash:
                raise ValueError("A configured flash gate and a continuous-lamp time range are required")
        except (ValueError, TypeError) as exc:
            return jsonify(success=False, error=str(exc)), 400
        targets = [api._target(api.VD2_COORDINATOR_DEVICE, command)]
        if confirm_flash_off:
            targets.append(api._target(api.VD2_COORDINATOR_DEVICE, "StopLive"))
        if block_flash:
            targets.append(api._target(flash_lamp.target, "BLOCK"))
        blocked = api._approval_or_response(
            f"coordinator.{command}" if channel is None else f"coordinator.{command}.{channel.upper()}",
            targets,
            payload, "vd2.coordinator", fields,
        )
        if blocked is not None:
            return blocked
        if command in {"SetAlignmentBurst", "StartAlignment", "StartAlignmentWithShutters"}:
            from pump_probe_v0_api import v0_uses_dg645

            if v0_uses_dg645(api.DG645_DEVICE):
                return jsonify(success=False, error="DG645 is in use by Pump Probe V0"), 409
        coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 85000)
        adjusts_preview = command in PREVIEW_ADJUSTMENTS
        with api._preview_lock if adjusts_preview else nullcontext():
            try:
                if confirm_flash_off:
                    # Do not change the sweep until the explicit BLOCK has been verified.
                    current = status(coordinator)["coordinator"]
                    if (not current.get("prepared") or current.get("dark_checkout")
                            or current["state"] not in {"ON", "RUNNING"}
                            or (current["state"] == "RUNNING"
                                and current.get("phase") not in {"live", "waiting_for_trigger"})):
                        return jsonify(success=False, error="Switching lamps requires standard VD2 preparation or Live"), 409
                    if current["state"] == "RUNNING":
                        coordinator.command_inout("StopLive")
                        if status(coordinator)["state"] != "ON":
                            return jsonify(success=False, error="VD2 Live did not confirm stopped"), 409
                    flash_lamp.set_manual(False)
                elif block_flash:
                    flash_lamp.release_manual()
                actual = coordinator.command_inout(command, *args)
            except Exception as exc:
                conflict = adjustment_conflict(exc)
                if conflict:
                    return jsonify(success=False, error=conflict), 409
                raise
            finally:
                cached_preview = None
                preview_status = None
        result = status(coordinator)
        if converter is not None:
            result["value"] = actual
        return jsonify(result)

    @routes.post("/alignment/continuous-lamp")
    @api._serialized_vd2_mutation
    def select_continuous_lamp():
        if not api.VD2_COORDINATOR_DEVICE:
            return jsonify(success=False, error="VD2 Tango coordinator is not selected"), 404
        _, rejected = api._mutation_payload(set())
        if rejected is not None:
            return rejected
        if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving"}:
            return jsonify(success=False, error="A VD2 measurement owns the optics"), 409

        target = api.ZABER_CONTINUOUS_LAMP_MM
        blocked = api._approval_or_response(
            "alignment.continuous-lamp", [api._target(api.ZABER_STAGE_DEVICE, "MoveAbsoluteMm")],
            {"target_mm": target}, "vd2.alignment.continuous-lamp", set(),
        )
        if blocked is not None:
            return blocked
        try:
            current = status(proxy(api.VD2_COORDINATOR_DEVICE, 5000))
            if (current["state"] != "ON" or not current["coordinator"].get("prepared")
                    or current["coordinator"].get("dark_checkout") or uses_flash_lamp(current["values"]["time_range"])):
                return jsonify(success=False, error="Select a continuous-lamp time range with VD2 idle"), 409
            lamp = api._flash_lamp.status()
            if lamp["managed"] or lamp["relay_requested"] is not False or lamp.get("error"):
                return jsonify(success=False, error="Verify the flash lamp is deactivated before moving the mirror"), 409

            def at_target(stage):
                position = stage.get("position_mm")
                return (stage.get("state") == "ON" and isinstance(position, (int, float))
                        and abs(position - target) <= api.ZABER_PRESET_TOLERANCE_MM)

            stage = api._zaber_stage_state()
            if stage.get("error") or stage.get("state") != "ON":
                return jsonify(success=False, error=stage.get("error") or "Zaber mirror must be ON"), 409
            readings = [stage.get(key) for key in ("position_mm", "minimum_mm", "maximum_mm")]
            if not (all(isinstance(value, (int, float)) and math.isfinite(value) for value in readings)
                    and readings[1] <= target <= readings[2]):
                return jsonify(success=False, error="The continuous-lamp preset is outside verified Zaber travel"), 409
            moved = not at_target(stage)
            if moved:
                proxy(api.ZABER_STAGE_DEVICE, 3000).command_inout("MoveAbsoluteMm", target)
                stage = api._zaber_stage_state()
                if stage.get("error") or (stage.get("state") != "MOVING" and not at_target(stage)):
                    return jsonify(success=False, error=stage.get("error") or "Zaber did not confirm the requested move"), 503
            return jsonify(success=True, command_sent=moved, target_mm=target, zaber_mirror=stage), (
                202 if stage.get("state") == "MOVING" else 200
            )
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503

    def lifecycle(prepare):
        authorization_required = api.authorization_required()
        fields = {"restore_id", "restore_mode"} if prepare and not authorization_required else set()
        payload, rejected = api._mutation_payload(fields)
        if rejected is not None:
            return rejected
        if authorization_required:
            return api._exact_plan_required()
        mode = payload.get("restore_mode", "default")
        if set(payload) - fields or mode not in ("default", "alignment", "dark") or payload.get("restore_id") is not None:
            return jsonify(success=False, error="Choose Standard preparation or the direct 1 us Alignment setup"), 400

        def action(steps):
            from pump_probe_v0_api import v0_uses_dg645
            from v0_experiment_shutdown import SD1, power_snapshot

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

            coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 85000)
            if not prepare:
                def stop_optics():
                    coordinator.command_inout("Unprepare")
                    steps.append({"step": "Direct Tango optical shutdown", "status": "CCD released; streak head parked; DG645 in standby"})

                result = api._shutdown_equipment(steps, shutdown_optics=stop_optics)
                return {**result, "readout_backend": "tango"}

            if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving", "processing"}:
                raise RuntimeError("Stop the VD2 measurement before Prepare")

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

            initial = status(coordinator)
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
                if mode == "dark":
                    coordinator.command_inout("PrepareDarkCheckout")
                else:
                    coordinator.command_inout("PrepareStandard")
                if mode == "alignment":
                    coordinator.command_inout("SetTimeRange", "1 us")
                focus_camera()
                result = status(coordinator)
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
            result = api._initialize_equipment(steps, **arguments)
            if mode == "alignment":
                result["restored"] = {"ui": {"tab": "alignment"}}
            return {**result, "readout_backend": "tango"}

        operation = "prepare" if prepare else "shutdown"
        if request.args.get("background") == "1":
            intent = {"restore_mode": mode} if prepare else None
            return api._start_lifecycle(operation, action, intent=intent)
        if not api._preparation_lock.acquire(blocking=False):
            return jsonify(success=False, error=api._vd2_busy_message()), 409
        steps = []
        try:
            return jsonify(success=True, **action(steps))
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc), steps=steps), 503
        finally:
            api._preparation_lock.release()

    @routes.post("/coordinator/prepare-measurement")
    def prepare_measurement():
        if not api.VD2_COORDINATOR_DEVICE:
            return jsonify(success=False, error="VD2 Tango coordinator is not selected"), 404
        return mutate("PrepareMeasurement")

    @routes.before_request
    def route_coordinator():
        if not api.VD2_COORDINATOR_DEVICE:
            return None
        path = request.path.removeprefix(routes.url_prefix)
        try:
            if request.method == "POST":
                if path in {"/initialize", "/deinitialize"}:
                    return lifecycle(path == "/initialize")
                if path in LIVE_COMMANDS:
                    return mutate(LIVE_COMMANDS[path])
                if path in PARAMETERS:
                    return mutate(*PARAMETERS[path])
                if path in {"/alignment/calibration",
                            "/alignment/open-shutters", "/alignment/flash-lamp", "/live/rolling-average"} or path.startswith(
                    ("/command/", "/parameter/", "/runtime/remoteex/", "/dcam/")
                ):
                    return jsonify(success=False, error="This operation has no direct Tango VD2 implementation"), 409
            if request.method == "GET" and path == "/recovery/options":
                return jsonify(success=True, options={"previous": None, "alignment": None, "point": None,
                                                      "dark_checkout_available": True})
            if (request.method, path) in {
                ("GET", "/state"), ("POST", "/refresh"), ("GET", "/runtime/state"), ("GET", "/preview")
            }:
                if operation_in_progress():
                    return deferred(path)
                coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 5000)
                try:
                    if path == "/runtime/state":
                        return jsonify(success=True, readout_backend="tango", hpdta_running=False,
                                       remoteex_running=False, device=status(coordinator))
                    if path == "/preview":
                        return preview(coordinator)
                    if path == "/refresh":
                        coordinator.command_inout("RefreshInstrumentValues")
                    return jsonify(status(coordinator))
                except Exception as exc:
                    if api.camera_serialization_timeout(exc):
                        return deferred(path)
                    raise
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503
        return None
