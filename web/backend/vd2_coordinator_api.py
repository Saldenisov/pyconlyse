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

from DeviceServers.cameras.hamamatsu_streak.live_display import LIVE_DISPLAY_HEADER, MAX_LIVE_AVERAGE
from DeviceServers.control.vd2_lamp_gate.usb_gate import LampGateError
from DeviceServers.instruments.dg645.vd2_timing import uses_flash_lamp
from web.backend.vd2_live_od import (
    DisplayBruit, background_key, calculate_display_od, collect_background, display_od_profiles, unpack_display,
)
from web.backend.vd2_spectral_reference import install_spectral_reference_route


LIVE_COMMANDS = {
    "/command/StartLive": "StartLive",
    "/command/StopAcquisition": "StopLive",
    "/alignment/start": "StartAlignment",
    "/command/StartLiveWithShutters": "StartLiveWithShutters",
    "/coordinator/prepare-measurement": "PrepareMeasurement",
    "/command/SaveDg645M9": "SaveDg645M9",
}


def exposure_ms(value):
    return float(str(value).strip().removesuffix(" ms"))


PARAMETERS = {
    "/parameter/camera_backend": ("SetCameraBackend", str),
    "/parameter/measurement_rate": ("SetRate", int),
    "/parameter/alignment_burst": ("SetAlignmentBurst", bool),
    "/parameter/dg645_burst": ("SetDg645Burst", bool),
    "/parameter/dg645_trigger_source": ("SetDg645TriggerSource", str),
    "/parameter/time_range": ("SetTimeRange", str),
    "/parameter/save_timing_profile": ("SaveTimingProfile", str),
    "/parameter/streak_mode": ("SetStreakMode", str),
    "/parameter/gate_mode": ("SetGateMode", str),
    "/parameter/streak_trigger_mode": ("SetStreakTriggerMode", str),
    "/parameter/streak_trigger_status": ("ResetStreakTrigger", str),
    "/parameter/live_exposure_time": ("SetLiveExposure", exposure_ms),
    "/parameter/wavelength_nm": ("SetWavelength", float),
    "/parameter/grating_index": ("SetGrating", int),
    "/parameter/mcp_gain": ("SetOperatingMcpGain", int),
    "/parameter/streak_shutter": ("SetStreakShutter", str),
    "/parameter/spectrograph_shutter": ("SetSpectrographShutter", str),
    **{f"/parameter/delay_{channel}": ("SetDelay", str, channel) for channel in "abcdefgh"},
}
PREVIEW_HEADER = struct.Struct("<qqHH")
PREVIEW_MEDIA_TYPE = "application/vnd.pyconlyse.vd2-preview"
HEAD_COMMAND_CHOICES = {
    "SetGateMode": ("Normal", "Gate", "Open Fixed"),
    "SetStreakTriggerMode": ("Single", "Cont"),
    "ResetStreakTrigger": ("Do Reset",),
}
PREVIEW_PNG_TYPE = "application/vnd.pyconlyse.vd2-preview+png"
PREVIEW_ADJUSTMENTS = {
    "SetCameraBackend",
    "SetWavelength", "SetGrating", "SetSpectrographShutter", "SetOperatingMcpGain", "SetDelay", "SetRate",
    "SetStreakShutter", "SetLiveExposure", "SetTimeRange", "SetStreakMode", "SetAlignmentBurst",
    "SetDg645Burst", "SetDg645TriggerSource",
    "SetGateMode", "SetStreakTriggerMode", "ResetStreakTrigger",
}
ADJUSTMENT_CONFLICTS = {
    "Unprepare VD2 before changing the camera server",
    "Close the DCAM readout before switching camera servers",
    "Close the LIMA readout before switching camera servers",
    "LIMA requires the Hamamatsu detector backend",
    "LIMA dark checkout requires closed shutters",
    "LIMA dark checkout requires closed shutters and external CCD triggers",
    "LIMA dark checkout requires 5 Hz",
    "Manual head controls are disabled for LIMA dark checkout",
    "Finish the VD2 measurement before adjusting Kymera",
    "Kymera must be ON before adjusting its controls",
    "Cannot read the Kymera shutter. Refresh the instrument status and retry.",
    "Select Open or Closed on the Kymera shutter before changing the optics",
    "Could not confirm the Kymera shutter closed. Check the shutter and retry.",
    "Kymera did not confirm the new setting. Its shutter was left closed.",
    "Kymera moved, but shutter reopening is unverified. Check the shutter.",
    "Kymera settings changed. Live calibration is unavailable. Restart Live to retry.",
    "Finish the VD2 measurement before adjusting II-Gain",
    "Prepare standard VD2 before setting II-Gain",
    "Start VD2 Live before adjusting II-Gain",
    "Wait for verified Live settings before adjusting II-Gain",
    "II-Gain is outside the configured VD2 Live range",
    "Finish the VD2 measurement before changing Live settings",
    "Prepare the 1 us VD2 sweep before saving M9",
    "DG645 Burst requires standard VD2 preparation",
    "Start Alignment Live before enabling Burst",
    "Select an external DG645 trigger for Burst",
    "Use DG645 Output to take control before enabling Burst",
    "Turn off DG645 Burst before selecting Internal",
    "Pairing requires zero burst delay and T0 on both pulses",
    "Pairing requires DG645 output prescales of one",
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
    "DG645 must be in standby",
    "DG645 must be ON with Burst off",
}


def adjustment_conflict(exc):
    descriptions = [str(error.desc) for error in exc.args if hasattr(error, "desc")]
    for description in descriptions or [str(exc)]:
        for line in description.splitlines():
            message = line.strip().removeprefix("RuntimeError: ").removeprefix("ValueError: ")
            if message in ADJUSTMENT_CONFLICTS:
                return message
    return None


def camera_backend(state):
    # Older coordinators only implement DCAM. Never accept device names from clients.
    backend = state.get("camera_backend", "dcam")
    if backend not in ("dcam", "lima"):
        raise RuntimeError("Unknown VD2 camera server")
    return backend


def camera_device(state, dcam):
    return "vd2/camera/lima" if camera_backend(state) == "lima" else dcam


def install_vd2_coordinator_routes(api):
    routes = api.pump_probe_vd2_api
    cached_preview = None
    cached_live_display = None
    cached_optical_density = None
    od_background = None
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
            "live_display_protocol": 3,
            "od_profiles_on_counts": camera_backend(state) == "dcam",
            "dg645_manual_burst": True,
            "spectral_reference_protocol": 3,
            "coordinator": state,
            "values": {
                "time_range": state["time_range"],
                "trigger_rate_hz": state.get("trigger_rate_hz"),
                "streak_mode": "Operate" if active else None,
                "live_exposure_time": "10 ms" if active else None,
                **state.get("optics", {}),
                **state.get("values", {}),
                "camera_backend": camera_backend(state),
                "operating_mcp_gain": state.get("operating_mcp_gain"),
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

    from vd2_reconnect import install_reconnect
    install_reconnect(api, proxy, status)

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

    def frame_response(frame, roi, profiles=None):
        _, payload, display, od = frame
        if display is None:
            return jsonify(payload)
        if request.headers.get("X-VD2-Previous-Frame") == payload["received_at"]:
            return preview_response(payload, display)
        if profiles:
            try:
                _, profile_payload, _, od = profiles()
                payload = dict(payload, display_mode="counts", od_background=profile_payload.get("od_background"),
                               od_profile_message=profile_payload.get("display_message", ""))
            except Exception as exc:
                payload = dict(payload, display_mode="counts", od_profile_message=api._control_error(exc))
        if roi and od is not None:
            x0, x1, y0, y1 = roi
            width, height = payload["width"], payload["height"]
            if od.shape == (height, width):
                bounds = (min(x0, width - 1), min(x1, width - 1), min(y0, height - 1), min(y1, height - 1))
                payload = dict(payload, od_profiles=display_od_profiles(od, bounds))
        return preview_response(payload, display)

    def live_display_settings():
        view = request.args.get("display", "counts")
        window = request.args.get("average", 1, type=int)
        first = request.args.get("first_abs", 1, type=int)
        span = request.args.get("span", 50, type=int)
        if view not in {"counts", "od"} or not 1 <= window <= MAX_LIVE_AVERAGE or first not in (0, 1) or not 1 <= span <= 1000:
            raise ValueError("Invalid Live display settings")
        return (view, window, first, span) if view == "od" or window > 1 else None

    def od_reference():
        method = request.args.get("od_method")
        if method not in {"mean", "spectral"}:
            raise ValueError("Choose Mean ABS/BASE or Spectral correction")
        if method == "mean":
            return None
        start = request.args.get("reference_start", 0, type=int)
        stop = request.args.get("reference_stop", type=int)
        center = request.args.get("reference_center", type=float)
        bandwidth = request.args.get("reference_bandwidth", 225.0, type=float)
        if bandwidth <= 0 or not math.isfinite(bandwidth) or (center is not None and not math.isfinite(center)):
            raise ValueError("Invalid spectral reference wavelength band")
        return start, stop, center, bandwidth

    def od_background_status(state):
        key = background_key(state)
        details = state.get("live_display", {})
        flash = uses_flash_lamp(state["time_range"])
        current = od_background if od_background and od_background.key == key else None
        # A recording already has its own validated dark reference. Never interrupt it.
        paired = api._paired_acquisition.preview_bruit() if details.get("paired") else None
        if details.get("paired") and not api._paired_acquisition.status()["active"]:
            return None, {"status": "waiting", "can_measure": False}
        can_measure = bool(key and details.get("od") and details.get("available") and state.get("frames")
                           and state.get("values", {}).get("dg_output") == "On"
                           and all(state.get("optics", {}).get(field) == "Open" for field in
                                   ("streak_shutter", "spectrograph_shutter")))
        if paired is not None:
            return paired, {"status": "ready", "can_measure": False}
        if current is None:
            stage = ("measure_flash" if flash else "block_light") if can_measure else "waiting"
        else:
            stage = "ready" if current.light_restored else "restore_light"
        return current, {"status": stage, "key": key, "flash": flash, "can_measure": can_measure,
                         "supports_flash_pause_confirmation": True}

    @routes.post("/live/od-background")
    @api._serialized_vd2_mutation
    def live_od_background():
        nonlocal od_background, cached_optical_density, preview_status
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
            cached_optical_density = preview_status = None
            return jsonify(success=True)
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503

    def calibration_for(state, width, height):
        nonlocal preview_axes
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
        return preview_axes[1] if configuration and preview_axes else {}

    install_spectral_reference_route(api, proxy, calibration_for)

    def detector_preview(ccd, state, now):
        nonlocal cached_preview
        encoding, data = ccd.ReadPreviewFrame()
        if encoding == "vd2-idle-v1":
            return dict(success=True, frame_available=False, stream_state="no_valid_image"), None
        if not data:
            return dict(success=True, frame_available=False, stream_state="waiting_for_frame"), None
        timestamp, stamp, width, height = PREVIEW_HEADER.unpack_from(data)
        if encoding != "vd2-preview-v1" or stamp < 0 or timestamp < 0 or not width or not height:
            raise RuntimeError("Invalid synchronized camera frame or metadata")
        image = np.frombuffer(data, dtype="<u2", offset=PREVIEW_HEADER.size).reshape(height, width)
        identity = (camera_backend(state), state.get("live_display", {}).get("stream_id"), stamp, timestamp)
        if cached_preview is not None and cached_preview[0] == identity:
            return cached_preview[1], cached_preview[2]
        low, high = int(image.min()), int(image.max())
        if low == high:
            display = bytes(image.size)
        else:
            display = ((image - low) * (255.0 / (high - low))).astype(np.uint8).tobytes()
        payload = {
            "success": True, "frame_available": True, "stream_state": "acquiring",
            "width": image.shape[1], "height": image.shape[0], "data_type": camera_backend(state).upper(),
            "camera_backend": camera_backend(state),
            "display_rescaled": True,
            "minimum": 0, "maximum": 255 if high > low else 0, "frame_stamp": stamp,
            "peak_counts": high, "camera_timestamp_us": timestamp,
            "received_at": datetime.now(timezone.utc).isoformat(),
        }
        calibration = calibration_for(state, width, height)
        if calibration:
            payload.update(calibration)
            if "calibration" in payload:
                api._alignment_readout.observe(payload, now, image)
            else:
                api._alignment_readout.unavailable()
        cached_preview = (identity, payload, display, now)
        return payload, display

    def displayed_frame(ccd, state, settings, now, roi, profiles):
        nonlocal cached_live_display
        view, window, first, span = settings
        details = state.get("live_display", {})
        if view == "od" and "od_method" in request.args:
            return frame_response(optical_density_frame(ccd, state, settings, now), roi)
        burst_start = details.get("burst_first_frame") if view == "od" else 0
        if burst_start and details.get("burst_first_abs") and not details.get("paired"):
            first = 1
        available = details.get("available")
        if details.get("paired"):
            run = api._paired_acquisition.status()
            phase = run.get("first_map_with_electrons")
            available = run.get("active") and type(phase) is bool
            if available:
                first = int(phase)
        if not available or burst_start is None:
            if view == "od":
                mode = state.get("values", {})
                message = ("Waiting for the first synchronized Burst pair. Check DG645 Output."
                           if mode.get("delay_burst_mode") == "On"
                           else "Enable synchronized Burst for the OD map.")
            else:
                message = "Rolling average is available during Live."
            return jsonify(success=True, frame_available=False, stream_state="display_unavailable",
                           display_message=message)
        detector_frame = None
        if request.args.get("alignment") == "1":
            detector_frame, _ = detector_preview(ccd, state, now)
        floor = details["first_valid_frame"]
        encoding, data = ccd.ReadLiveDisplay([window, burst_start, first, floor])
        if encoding == "vd2-live-phase-lost":
            return jsonify(success=True, frame_available=False, stream_state="display_unavailable",
                           display_message="Burst timing was interrupted. Restart Live to recover the ABS/BASE phase.")
        if encoding == "vd2-live-wait" and not data:
            return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
        timestamp, stamp, width, height, samples = LIVE_DISPLAY_HEADER.unpack_from(data)
        if (encoding != "vd2-live-display-v1" or timestamp < 0 or stamp < 0 or
                not width or not height or not 1 <= samples <= window):
            raise RuntimeError("Invalid reduced camera Live frame")
        identity = (camera_backend(state), details.get("stream_id"), settings, first, detector_frame is not None,
                    burst_start, floor, timestamp, stamp, samples)
        if cached_live_display is not None and cached_live_display[0] == identity:
            return frame_response(cached_live_display, roi, profiles)
        image = np.frombuffer(data, dtype="<f4", offset=LIVE_DISPLAY_HEADER.size).reshape(height, width)
        payload = {
            "success": True, "frame_available": True, "stream_state": "acquiring",
            "width": width, "height": height, "display_mode": view, "average_samples": samples,
            "camera_backend": camera_backend(state),
            "display_rescaled": True, "frame_stamp": stamp, "camera_timestamp_us": timestamp,
            "received_at": datetime.now(timezone.utc).isoformat(),
        }
        payload.update(calibration_for(state, width, height))
        if detector_frame and detector_frame.get("calibration"):
            payload["alignment_frame_id"] = detector_frame["received_at"]
        if view == "od":
            valid = np.isfinite(image)
            display = np.zeros(image.shape, dtype=np.uint8)
            display[valid] = np.rint(128 + 127 * np.clip(image[valid] / span, -1, 1)).astype(np.uint8)
            payload.update(minimum=1, maximum=255, od_span_mod=span)
            if not valid.any():
                payload["display_message"] = "OD unavailable. Both phases need positive detector counts."
        else:
            low, high = float(image.min()), float(image.max())
            display = ((image - low) * (255.0 / (high - low))).astype(np.uint8) if high > low else np.zeros(image.shape, dtype=np.uint8)
            payload.update(minimum=0, maximum=255 if high > low else 0, peak_counts=round(high))
        cached_live_display = (identity, payload, display.tobytes(), image if view == "od" else None)
        return frame_response(cached_live_display, roi, profiles)

    def optical_density_frame(ccd, state, settings, now):
        nonlocal cached_optical_density
        _, window, first, span = settings
        details = state.get("live_display", {})
        bruit, info = od_background_status(state)

        def waiting(message):
            payload = dict(success=True, frame_available=False, stream_state="display_unavailable",
                           display_message=message, od_background=info)
            return None, payload, None, None

        if not details.get("od"):
            return waiting("Start synchronized streak-camera readout for Optical Density.")
        if info["status"] != "ready":
            return waiting({
                "measure_flash": "Background required for these camera settings.",
                "block_light": "",
                "restore_light": "Background measured. Restore the light, then confirm.",
                "waiting": "Measure background in illuminated Live before recording.",
            }[info["status"]])
        burst = state.get("values", {}).get("delay_burst_mode") == "On"
        origin = details.get("burst_first_frame") if burst else details.get("alternating_first_frame")
        if origin is None:
            return waiting("Waiting for the first synchronized Burst pair. Check DG645 Output.")
        if details.get("paired"):
            run = api._paired_acquisition.status()
            if run.get("active") and type(run.get("first_map_with_electrons")) is bool:
                first = int(run["first_map_with_electrons"])
        floor = max(1, details["first_valid_frame"])
        if isinstance(bruit, DisplayBruit):
            if bruit.stream == details["stream_id"]:
                floor = max(floor, bruit.floor)
            background = bruit.image
        else:
            background = bruit
        detector_frame = None
        if request.args.get("alignment") == "1":
            detector_frame, _ = detector_preview(ccd, state, now)
        # The synchronized ELYSE preview and recording both use 100 ms pairs.
        # Never continue alternating through a lost pulse on this clock.
        synchronized_preview = burst and details.get("burst_first_abs") and not details.get("paired")
        if synchronized_preview:
            first = 1
        fixed_pair_clock = int(burst and bool(details.get("paired") or synchronized_preview))
        encoding, data = ccd.ReadOpticalDensityFrames([window, origin, first, floor, fixed_pair_clock])
        if encoding == "vd2-live-phase-lost":
            return waiting("Burst timing was interrupted. Restart Live to recover the ABS/BASE phase.")
        if encoding == "vd2-live-wait" and not data:
            return waiting(f"Waiting for {window} complete ABS/BASE {'pair' if window == 1 else 'pairs'}.")
        if encoding != "vd2-od-means-v1":
            raise RuntimeError("DCAM did not return ABS and BASE means")
        timestamp, stamp, width, height, means = unpack_display(data, 2, window)
        reference = od_reference()
        identity = ("od", settings, reference, detector_frame is not None, details["stream_id"],
                    id(background), origin, first, floor, timestamp, stamp)
        if cached_optical_density is not None and cached_optical_density[0] == identity:
            return cached_optical_density
        calibration = calibration_for(state, width, height)
        try:
            image = calculate_display_od(means, background, calibration.get("calibration", {}), reference)
        except ValueError as exc:
            return waiting(str(exc))
        valid = np.isfinite(image)
        display = np.zeros(image.shape, dtype=np.uint8)
        display[valid] = np.rint(128 + 127 * np.clip(image[valid] / span, -1, 1)).astype(np.uint8)
        payload = {
            "success": True, "frame_available": True, "stream_state": "acquiring",
            "width": width, "height": height, "display_mode": "od", "average_samples": window,
            "display_rescaled": True, "frame_stamp": stamp, "camera_timestamp_us": timestamp,
            "received_at": datetime.now(timezone.utc).isoformat(), "od_background": info,
            "minimum": 1, "maximum": 255, "od_span_mod": span, **calibration,
        }
        if detector_frame and detector_frame.get("calibration"):
            payload["alignment_frame_id"] = detector_frame["received_at"]
        if not valid.any():
            payload["display_message"] = "OD needs positive ABS and BASE counts after background subtraction."
        cached_optical_density = (identity, payload, display.tobytes(), image)
        return cached_optical_density

    def preview(coordinator):
        nonlocal preview_status
        try:
            display_settings = live_display_settings()
            roi = None
            profile_settings = None
            od_map = display_settings and display_settings[0] == "od"
            if od_map or "od_average" in request.args:
                raw_roi = request.args.get("od_roi", "")
                if raw_roi:
                    roi = tuple(int(value) for value in raw_roi.split(","))
                    if len(roi) != 4 or not (0 <= roi[0] <= roi[1] and 0 <= roi[2] <= roi[3]):
                        raise ValueError("Invalid OD profile region")
                if od_map and "od_method" in request.args:
                    od_reference()
                elif not od_map and roi:
                    window = request.args.get("od_average", type=int)
                    if window is None or not 1 <= window <= MAX_LIVE_AVERAGE:
                        raise ValueError("Invalid OD profile averaging window")
                    od_reference()
                    profile_settings = ("od", window, request.args.get("first_abs", 1, type=int), 50)
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 400
        now = monotonic()
        if not api._preview_lock.acquire(blocking=False):
            cached = cached_preview
            if not display_settings and not profile_settings and cached and now - cached[3] < .4:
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
            ccd = proxy(camera_device(state, api.VD2_COORDINATOR_CCD), 5000)
            profiles = (lambda: optical_density_frame(ccd, state, profile_settings, now)) if profile_settings else None
            if display_settings:
                return displayed_frame(ccd, state, display_settings, now, roi, profiles)
            payload, display = detector_preview(ccd, state, now)
            return frame_response((None, payload, display, None), roi, profiles)
        finally:
            api._preview_lock.release()

    @api._serialized_vd2_mutation
    def mutate(command, converter=None, channel=None):
        nonlocal cached_preview, preview_status
        phase = api._protocol_hardware_phase() if command not in HEAD_COMMAND_CHOICES else None
        if phase in {"preparing", "acquiring", "saving"} or (command == "SetCameraBackend" and phase == "processing"):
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
                if command == "SetCameraBackend" and (set(payload) != {"value"} or raw_value not in ("dcam", "lima")):
                    raise ValueError("Choose DCAM or LIMA")
                if converter is bool:
                    if type(raw_value) is not bool:
                        raise ValueError("Choose value true or false")
                elif raw_value is None or isinstance(raw_value, bool):
                    raise ValueError("A parameter value is required")
                if converter is int and not (type(raw_value) is int or
                                             isinstance(raw_value, str) and raw_value.isdecimal()):
                    raise ValueError("An integer parameter value is required")
                args = [converter(raw_value)]
                if command in HEAD_COMMAND_CHOICES and args[0] not in HEAD_COMMAND_CHOICES[command]:
                    raise ValueError(f"Choose one of {', '.join(HEAD_COMMAND_CHOICES[command])}")
                if command == "SetDg645TriggerSource" and args[0] not in {"Internal", "Ext. rising", "Ext. falling"}:
                    raise ValueError("Choose Internal, Ext. rising or Ext. falling")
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
        if command in {"SetAlignmentBurst", "SetDg645Burst", "SetDg645TriggerSource", "StartAlignment",
                       "StartAlignmentWithShutters"}:
            from pump_probe_v0_api import v0_uses_dg645

            if v0_uses_dg645(api.DG645_DEVICE):
                return jsonify(success=False, error="DG645 is in use by Pump Probe V0"), 409
        coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 85000)
        adjusts_preview = command in PREVIEW_ADJUSTMENTS
        with api._preview_lock if adjusts_preview else nullcontext():
            try:
                if command == "SetCameraBackend":
                    current = status(coordinator)["coordinator"]
                    if "camera_switchable" not in current:
                        return jsonify(success=False, error="Update the VD2 coordinator to select LIMA"), 409
                    if current["camera_switchable"] is not True:
                        return jsonify(success=False, error="Unprepare VD2 before changing the camera server"), 409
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
        if command == "SetCameraBackend" and (actual != args[0] or camera_backend(result["coordinator"]) != args[0]):
            return jsonify(success=False, error="VD2 did not confirm the requested camera server"), 503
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
        fields = {"restore_id", "restore_mode", "camera_backend"} if prepare and not authorization_required else set()
        payload, rejected = api._mutation_payload(fields)
        if rejected is not None:
            return rejected
        if authorization_required:
            return api._exact_plan_required()
        mode = payload.get("restore_mode", "default")
        requested = payload.get("camera_backend", "dcam")
        if requested not in ("dcam", "lima") or (requested == "lima" and mode != "dark"):
            return jsonify(success=False, error="Choose DCAM or use LIMA with Dark checkout"), 400
        if set(payload) - fields or mode not in ("default", "alignment", "dark") or payload.get("restore_id") is not None:
            return jsonify(success=False, error="Choose Standard preparation or the direct 1 us Alignment setup"), 400

        def action(steps):
            nonlocal cached_preview, preview_status
            from pump_probe_v0_api import v0_uses_dg645
            from v0_experiment_shutdown import SD1, power_snapshot

            coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 85000)
            if prepare:
                if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving", "processing"}:
                    raise RuntimeError("Stop the VD2 measurement before Prepare")
                initial = status(coordinator)
                state = initial["coordinator"]
                current = camera_backend(state)
                if current != requested and "camera_backend" not in payload:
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
            with api._preview_lock:
                cached_preview = preview_status = None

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
                    steps.append({"step": "Direct Tango optical shutdown", "status": "CCD released; streak head parked; DG645 in standby"})

                result = api._shutdown_equipment(steps, shutdown_optics=stop_optics)
                return {**result, "readout_backend": "tango"}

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
            result = api._initialize_equipment(steps, **arguments)
            if mode == "alignment":
                result["restored"] = {"ui": {"tab": "alignment"}}
            return {**result, "readout_backend": "tango", "camera_backend": requested}

        operation = "prepare" if prepare else "shutdown"
        if request.args.get("background") == "1":
            intent = {"restore_mode": mode, "camera_backend": requested} if prepare else None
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

    @routes.post("/alignment/confirmed-start")
    def confirmed_alignment_start():
        if not api.VD2_COORDINATOR_DEVICE:
            return jsonify(success=False, error="VD2 Tango coordinator is not selected"), 404
        try:
            return mutate("StartAlignmentWithShutters")
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503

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
                state = status(proxy(api.VD2_COORDINATOR_DEVICE, 5000))["coordinator"]
                return jsonify(success=True, options={"previous": None, "alignment": None, "point": None,
                                                      "camera_backend": camera_backend(state),
                                                      "camera_switchable": state.get("camera_switchable") is True,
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
