"""Per-coordinator preview readers and display caches. Hardware mutations stay in their routes."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Callable
import math
import struct

from flask import jsonify, request
import numpy as np

from DeviceServers.cameras.hamamatsu_streak.live_display import LIVE_DISPLAY_HEADER, MAX_LIVE_AVERAGE
from web.backend.vd2_coordinator_contract import camera_backend, camera_device
from web.backend.vd2_live_od import DisplayBruit, calculate_display_od, display_od_profiles, unpack_display
from web.backend.vd2_od_background import install_od_background
from web.backend.vd2_preview_wire import make_preview_response, scale_average, scale_detector, scale_od
from web.backend.vd2_spectral_reference import install_spectral_reference_route


PREVIEW_HEADER = struct.Struct("<qqHH")


@dataclass(frozen=True, slots=True)
class _PendingDisplay:
    """Bind the pixels to this generation's responder before releasing the camera."""

    respond: Callable
    payload: dict
    display: bytes

    def encode(self):
        return self.respond(self.payload, self.display)


@dataclass(eq=False)
class DisplayFrame:
    identity: tuple | None
    payload: dict
    display: bytes | None
    od: np.ndarray | None = None
    background: np.ndarray | None = None
    profiles: dict = field(default_factory=dict)

    def pixels(self):
        # A counts view needs only the physical OD profiles. Render the map
        # once if a viewer also requests its pixels, under the preview lock.
        if self.display is None and self.od is not None:
            self.display = scale_od(self.od, self.payload["od_span_mod"])
        return self.display

    def profiles_for(self, bounds):
        # Bound each immutable OD frame to two viewer regions. Profiles depend on
        # physical OD values, including values clipped in the displayed pixels.
        if bounds not in self.profiles:
            if len(self.profiles) == 2:
                self.profiles.pop(next(iter(self.profiles)))
            self.profiles[bounds] = display_od_profiles(self.od, bounds)
        return self.profiles[bounds]


@dataclass(eq=False)
class PreviewCache:
    detector: tuple | None = None
    live: DisplayFrame | None = None
    optical_density: DisplayFrame | None = None
    status: tuple | None = None
    axes: tuple | None = None
    devices: dict = field(default_factory=dict)
    respond: Callable = field(default_factory=make_preview_response)

    def invalidate_od(self):
        self.status = self.optical_density = None
        self.respond = make_preview_response()

    def clear_frames(self):
        # Release wire variants too. Clients already encoding a response keep
        # their local copy until they finish, without repopulating this cache.
        self.detector = self.live = self.optical_density = None
        self.respond = make_preview_response()

    def clear(self):
        self.status = None
        self.clear_frames()


def install_preview(api, proxy, status, clock):
    cache = PreviewCache()
    # Coalesce simultaneous viewers, independently of access to the camera.
    preview_owner = Lock()
    od_background_status = install_od_background(api, proxy, cache.invalidate_od)

    def end_stream():
        readout = getattr(api, "_alignment_readout", None)
        if readout is not None:
            readout.end_stream()

    stream_epoch = object()
    # Only the preview owner starts a read. Fallback encoders take a local
    # copy of its epoch before looking at pixels shared with that reader.
    read_epoch = stream_epoch
    last_received = None

    def received_at():
        # This ISO value is also the browser's frame ID. After a reconnect
        # two different reads can fall on one coarse Windows clock tick.
        # Only the preview owner creates IDs. Don't pin a clock reset to the past.
        nonlocal last_received
        now = datetime.now(timezone.utc)
        if last_received is not None and now <= last_received < now + timedelta(seconds=1):
            now = last_received + timedelta(microseconds=1)
        last_received = now
        return now.isoformat()

    def clear_preview(*, stopped=False):
        nonlocal stream_epoch
        if stopped:
            # StopLive must not wait behind a stalled frame transfer.
            stream_epoch = object()
        cache.clear()
        if stopped:
            end_stream()

    def frame_response(frame, roi, profiles=None):
        payload, display = frame.payload, frame.pixels()
        if display is None:
            return jsonify(payload)
        if request.headers.get("X-VD2-Previous-Frame") == payload["received_at"]:
            return _PendingDisplay(cache.respond, payload, display)
        if profiles:
            try:
                frame = profiles()
                profile_payload = frame.payload
                payload = dict(payload, display_mode="counts", od_background=profile_payload.get("od_background"),
                               od_profile_message=profile_payload.get("display_message", ""))
            except Exception as exc:
                # The counts already read are usable. Reconnect before the next request.
                cache.devices.clear()
                cache.clear()
                payload = dict(payload, display_mode="counts", od_profile_message=api._control_error(exc))
        if roi and frame.od is not None:
            x0, x1, y0, y1 = roi
            width, height = payload["width"], payload["height"]
            if frame.od.shape == (height, width):
                bounds = (min(x0, width - 1), min(x1, width - 1), min(y0, height - 1), min(y1, height - 1))
                payload = dict(payload, od_profiles=frame.profiles_for(bounds))
        return _PendingDisplay(cache.respond, payload, display)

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

    def calibration_for(state, width, height):
        configuration = state.get("preview_configuration")
        if not configuration:
            return {}
        identity = configuration, width, height
        cached = cache.axes
        if cached is None or cached[0] != identity:
            try:
                from vd2_direct_recording import recording_axes, reference_calibration_key
                axes = recording_axes(configuration)
                _, (wavelengths, spectral_id, columns), delays, time_profile = axes
                key = api.alignment_calibration_key(configuration, width, height)
                cached = (identity, {
                    "calibration_key": key, "intensity_key": key, "measurement_key": key,
                    "calibration": {"width": width, "height": height, "wavelengths": wavelengths,
                                    "timedelays": delays.tolist(), "time_unit": time_profile["unit"],
                                    "wavelength_unit": "nm", "source": "direct_tango",
                                    "center_wavelength_nm": configuration["optics"].get("wavelength_nm"),
                                    "spectral_calibration": [spectral_id, columns], "calibration_key": key,
                                    "reference_calibration_key": reference_calibration_key(axes, configuration)},
                })
            except (KeyError, ValueError, RuntimeError) as exc:
                cached = (identity, {"calibration_error": str(exc)})
            cache.axes = cached
        return cached[1]

    install_spectral_reference_route(api, proxy, calibration_for)
    from vd2_plan_reference import install_plan_reference
    install_plan_reference(api, proxy)

    def detector_preview(ccd, state, now):
        encoding, data = ccd.ReadPreviewFrame()
        if encoding == "vd2-idle-v1":
            cache.detector = None
            return dict(success=True, frame_available=False, stream_state="no_valid_image"), None
        if not data:
            cache.detector = None
            return dict(success=True, frame_available=False, stream_state="waiting_for_frame"), None
        timestamp, stamp, width, height = PREVIEW_HEADER.unpack_from(data)
        if encoding != "vd2-preview-v1" or stamp < 0 or timestamp < 0 or not width or not height:
            raise RuntimeError("Invalid synchronized camera frame or metadata")
        if len(data) != PREVIEW_HEADER.size + 2 * width * height:
            raise RuntimeError("Invalid synchronized camera frame size")
        backend = camera_backend(state)
        identity = (backend, state.get("live_display", {}).get("stream_id"), stamp, timestamp, width, height)
        cached = cache.detector
        if cached is not None and cached[0] == identity:
            return cached[1], cached[2]
        image = np.frombuffer(data, dtype="<u2", offset=PREVIEW_HEADER.size).reshape(height, width)
        low, high = int(image.min()), int(image.max())
        display = scale_detector(image, low, high)
        payload = {
            "success": True, "frame_available": True, "stream_state": "acquiring",
            "width": image.shape[1], "height": image.shape[0], "data_type": backend.upper(),
            "camera_backend": backend,
            "display_rescaled": True,
            "minimum": 0, "maximum": 255 if high > low else 0, "frame_stamp": stamp,
            "peak_counts": high, "camera_timestamp_us": timestamp,
            "received_at": received_at(),
        }
        calibration = calibration_for(state, width, height)
        if calibration:
            payload.update(calibration)
            if "calibration" in payload:
                api._alignment_readout.observe(payload, now, image)
            else:
                api._alignment_readout.unavailable()
        cache.detector = (identity, payload, display, now)
        return payload, display

    def displayed_frame(ccd, state, settings, now, roi, profiles):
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
            cache.live = None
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
            cache.live = None
            return jsonify(success=True, frame_available=False, stream_state="display_unavailable",
                           display_message="Burst timing was interrupted. Restart Live to recover the ABS/BASE phase.")
        if encoding == "vd2-live-wait" and not data:
            cache.live = None
            return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
        timestamp, stamp, width, height, samples = LIVE_DISPLAY_HEADER.unpack_from(data)
        if (encoding != "vd2-live-display-v1" or timestamp < 0 or stamp < 0 or
                not width or not height or not 1 <= samples <= window or
                len(data) != LIVE_DISPLAY_HEADER.size + 4 * width * height):
            raise RuntimeError("Invalid reduced camera Live frame")
        identity = (camera_backend(state), details.get("stream_id"), settings, first, detector_frame is not None,
                    burst_start, floor, timestamp, stamp, samples, width, height)
        cached = cache.live
        if cached is not None and cached.identity == identity:
            return frame_response(cached, roi, profiles)
        image = np.frombuffer(data, dtype="<f4", offset=LIVE_DISPLAY_HEADER.size).reshape(height, width)
        payload = {
            "success": True, "frame_available": True, "stream_state": "acquiring",
            "width": width, "height": height, "display_mode": view, "average_samples": samples,
            "camera_backend": camera_backend(state),
            "display_rescaled": True, "frame_stamp": stamp, "camera_timestamp_us": timestamp,
            "received_at": received_at(),
        }
        payload.update(calibration_for(state, width, height))
        if detector_frame and detector_frame.get("calibration"):
            payload["alignment_frame_id"] = detector_frame["received_at"]
        if view == "od":
            payload.update(minimum=1, maximum=255, od_span_mod=span)
            if not np.isfinite(image).any():
                payload["display_message"] = "OD unavailable. Both phases need positive detector counts."
            frame = DisplayFrame(identity, payload, None, image)
        else:
            low, high = float(image.min()), float(image.max())
            display = scale_average(image, low, high)
            payload.update(minimum=0, maximum=255 if high > low else 0, peak_counts=round(high))
            frame = DisplayFrame(identity, payload, display)
        cache.live = frame
        return frame_response(frame, roi, profiles)

    def optical_density_frame(ccd, state, settings, now):
        _, window, first, span = settings
        details = state.get("live_display", {})
        bruit, info = od_background_status(state)

        def waiting(message):
            payload = dict(success=True, frame_available=False, stream_state="display_unavailable",
                           display_message=message, od_background=info)
            cache.optical_density = None
            return DisplayFrame(None, payload, None)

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
            phase = run.get("first_map_with_electrons")
            if not run.get("active") or type(phase) is not bool:
                info = {"status": "waiting", "can_measure": False}
                return waiting("Waiting for the first synchronized Burst pair. Check DG645 Output.")
            first = int(phase)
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
                    origin, first, floor, timestamp, stamp, width, height, fixed_pair_clock, info)
        cached = cache.optical_density
        # Keep a reference instead of id(background), which may be reused after a recording.
        if cached is not None and cached.background is background and cached.identity == identity:
            return cached
        calibration = calibration_for(state, width, height)
        try:
            image = calculate_display_od(means, background, calibration.get("calibration", {}), reference)
        except ValueError as exc:
            return waiting(str(exc))
        payload = {
            "success": True, "frame_available": True, "stream_state": "acquiring",
            "width": width, "height": height, "display_mode": "od", "average_samples": window,
            "display_rescaled": True, "frame_stamp": stamp, "camera_timestamp_us": timestamp,
            "received_at": received_at(), "od_background": info,
            "minimum": 1, "maximum": 255, "od_span_mod": span, **calibration,
        }
        if detector_frame and detector_frame.get("calibration"):
            payload["alignment_frame_id"] = detector_frame["received_at"]
        if not np.isfinite(image).any():
            payload["display_message"] = "OD needs positive ABS and BASE counts after background subtraction."
        frame = DisplayFrame(identity, payload, None, image, background)
        cache.optical_density = frame
        return frame

    def preview_device(name):
        # Only accessed under _preview_lock. Never share a preview timeout or
        # a failed connection with an instrument command or a state refresh.
        if name not in cache.devices:
            cache.devices[name] = proxy(name, 5000)
        return cache.devices[name]

    def stream_key(state):
        return (camera_backend(state), state.get("live_display", {}).get("stream_id"),
                state.get("preview_configuration"))

    def finish_preview(result, epoch):
        if not isinstance(result, _PendingDisplay):
            return result
        # Stop can finish during either the camera transfer or compression.
        # Never publish a frame from the stopped stream in either case.
        if epoch is stream_epoch:
            response = result.encode()
            if epoch is stream_epoch:
                return response
        return jsonify(
            success=True, frame_available=False, stream_state="no_valid_image"
        )

    def preview():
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
        now = clock()

        def fallback():
            epoch = read_epoch
            respond = cache.respond
            cached = cache.detector
            if not display_settings and not profile_settings and cached and now - cached[3] < .4:
                pending = _PendingDisplay(respond, cached[1], cached[2])
                return finish_preview(pending, epoch)
            return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")

        if not preview_owner.acquire(blocking=False):
            return fallback()
        if not api._preview_lock.acquire(blocking=False):
            preview_owner.release()
            return fallback()
        try:
            try:
                result = read_preview(now, display_settings, roi, profile_settings)
            finally:
                api._preview_lock.release()
            # A slow PNG or gzip must not delay instrument changes. A change
            # replaces the responder, so a late encode cannot repopulate it.
            return finish_preview(result, read_epoch)
        finally:
            preview_owner.release()

    def read_preview(now, display_settings, roi, profile_settings):
        nonlocal read_epoch
        read_epoch = stream_epoch
        try:
            previous = cache.status
            if previous is None or now - previous[0] > 1:
                cache.devices.clear()
            if previous is None or now - previous[0] >= .3:
                state = status(preview_device(api.VD2_COORDINATOR_DEVICE))["coordinator"]
                if previous and stream_key(previous[1]) != stream_key(state):
                    cache.clear_frames()
                    end_stream()
                cache.status = (now, state)
            else:
                state = previous[1]
            if state["state"] != "RUNNING":
                cache.clear_frames()
                cache.devices.clear()
                end_stream()
            if state["state"] == "FAULT":
                return jsonify(success=False, error=state["error"]), 503
            if state["state"] != "RUNNING":
                return jsonify(success=True, frame_available=False, stream_state="no_valid_image")
            if state.get("preview_configuration_pending"):
                cache.clear_frames()
                api._alignment_readout.unavailable()
                return jsonify(success=True, frame_available=False, stream_state="waiting_for_frame")
            ccd = preview_device(camera_device(state, api.VD2_COORDINATOR_CCD))
            profiles = (lambda: optical_density_frame(ccd, state, profile_settings, now)) if profile_settings else None
            if display_settings:
                return displayed_frame(ccd, state, display_settings, now, roi, profiles)
            payload, display = detector_preview(ccd, state, now)
            return frame_response(DisplayFrame(None, payload, display), roi, profiles)
        except Exception:
            cache.devices.clear()
            cache.clear()
            raise
        finally:
            if read_epoch is not stream_epoch:
                # The camera replied after Stop. Discard its history and
                # responder before a new stream can take the lock.
                cache.clear()
                end_stream()

    return preview, clear_preview
