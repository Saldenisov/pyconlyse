"""Find the electron arrival and a usable lamp reference on calibrated VD2 frames."""

from dataclasses import dataclass
import json
from time import monotonic, sleep
from uuid import uuid4

from flask import jsonify
import numpy as np

from web.backend.vd2_live_od import background_key, collect_background


REFERENCE_GUARD_ROWS = 10
SAMPLE_POSITION_TOLERANCE_MM = 0.02


def _difference(image, baseline):
    if image.shape != baseline.shape or image.ndim != 2 or not np.isfinite(image).all() or not np.isfinite(baseline).all():
        raise ValueError("Invalid or mismatched spectral reference frames")
    return image - baseline


def _noise(values, axis=None):
    center = np.median(values, axis=axis, keepdims=True)
    return np.maximum(1., 1.4826 * np.median(np.abs(values - center), axis=axis))


def _runs(mask):
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    return [(int(start), int(stop)) for start, stop in edges.reshape(-1, 2)]


def detect_cherenkov(beam, dark, wavelengths):
    signal = _difference(beam, dark)
    axis = np.asarray(wavelengths, dtype=float)
    if axis.shape != (signal.shape[1],) or not np.isfinite(axis).all():
        raise ValueError("Invalid calibrated wavelength axis")
    signal -= np.median(signal, axis=0)
    threshold = 5 * _noise(signal, axis=0)
    support = (signal > threshold).sum(axis=1)
    broad = support >= max(6, int(np.ceil(signal.shape[1] * .05)))
    strong = (signal > 2 * threshold).sum(axis=1) >= max(6, int(np.ceil(signal.shape[1] * .10)))
    rows = np.flatnonzero(broad & (strong | np.r_[broad[1:], False]))
    if not rows.size:
        raise ValueError("No clear Cherenkov signal. Check water, Faraday and trigger, then repeat detection.")
    arrival = int(rows[0])
    end = next(stop for start, stop in _runs(broad) if start <= arrival < stop)
    profile = signal[arrival:end].mean(axis=0)
    significant = profile > threshold
    # Bridge short gaps within the trace and rule out isolated hot columns.
    connected = significant.copy()
    for left, right in _runs(~significant):
        if left > 0 and right < significant.size and right - left <= 2:
            connected[left:right] = True
    bands = [(left, right) for left, right in _runs(connected) if significant[left:right].sum() >= 4]
    if not bands:
        raise ValueError("Could not measure a continuous Cherenkov wavelength band")
    left, right = max(bands, key=lambda span: profile[slice(*span)].sum())
    low, high = map(float, sorted((axis[left], axis[right - 1])))
    if high <= low:
        raise ValueError("Invalid calibrated Cherenkov wavelength band")
    return arrival, (low, high)


def reference_window(light, dark, wavelengths, band, arrival):
    end = arrival - REFERENCE_GUARD_ROWS
    if end < 2:
        raise ValueError("Electron arrival leaves no pre-pulse reference window")
    axis = np.asarray(wavelengths)
    columns = (axis >= band[0]) & (axis <= band[1])
    if axis.size != light.shape[1] or columns.sum() < 4:
        raise ValueError("The reference band must span at least four calibrated columns")
    signal = _difference(light, dark)[:end, columns]
    threshold = 5 * _noise(dark[:, columns], axis=0)
    lit = (signal > threshold).sum(axis=1) >= max(4, int(np.ceil(signal.shape[1] * .10)))
    candidates = [(start, stop) for start, stop in _runs(lit) if stop - start >= 2]
    if not candidates:
        raise ValueError("No illuminated pre-pulse window. Restore the reference light and verify its timing.")
    strength = np.mean(np.minimum(signal, np.quantile(signal, .95, axis=1, keepdims=True)), axis=1)
    return max(candidates, key=lambda span: (span[1] - span[0], strength[slice(*span)].sum()))


def _mean_at_gain(coordinator, ccd, gain, normal_gain):
    if gain == normal_gain:
        return collect_background(ccd)
    try:
        if int(coordinator.command_inout("SetMcpGain", gain)) != gain:
            raise RuntimeError("Camera did not confirm the requested II-Gain")
        return collect_background(ccd)
    finally:
        try:
            if int(coordinator.command_inout("SetMcpGain", normal_gain)) != normal_gain:
                raise RuntimeError("Camera did not confirm normal II-Gain")
        except Exception as exc:
            try:
                coordinator.command_inout("StopLive")
            except Exception as stop_error:
                raise RuntimeError("Could not restore II-Gain or confirm Live stopped. Keep light blocked.") from stop_error
            raise RuntimeError("Could not restore II-Gain. Live was stopped. Keep light blocked.") from exc


@dataclass
class _ReferenceRun:
    token: str
    expires: float
    signature: tuple
    normal_dark: np.ndarray
    gain: int
    dark: np.ndarray
    pulse: tuple[int, tuple[float, float]] | None = None


def _move_reference_sample(api, proxy, target, expected):
    stage = api._owis_sample_stage_state()
    position = stage.get("position_mm")
    low, high = stage.get("minimum_mm"), stage.get("maximum_mm")
    if (stage.get("error") or stage.get("state") != "ON" or stage.get("axis_state") != "ON"
            or not all(isinstance(value, (int, float)) and np.isfinite(value) for value in (position, low, high))):
        raise ValueError("Verify the OWIS sample stage position and travel limits")
    if not low <= target <= high:
        raise ValueError(f"Water or sample position must be within {low:g}–{high:g} mm")
    if abs(position - target) <= SAMPLE_POSITION_TOLERANCE_MM:
        return position
    if abs(position - expected) > SAMPLE_POSITION_TOLERANCE_MM:
        raise ValueError("OWIS sample position changed. Check the stage before continuing.")
    device = proxy(api.OWIS_SAMPLE_DEVICE, 2500)
    axis = api.OWIS_SAMPLE_AXIS
    try:
        reply = device.command_inout("move_axis", [axis, target])
        if str(reply) != "0":
            raise RuntimeError(f"OWIS refused the move: {reply}")
        deadline = monotonic() + 40
        while monotonic() < deadline:
            sample = api._owis_sample_stage_state()
            if sample.get("error") or sample.get("axis_state") not in ("ON", "MOVING"):
                raise RuntimeError("Lost verified OWIS position during the move")
            actual = sample.get("position_mm")
            if sample.get("axis_state") == "ON" and actual is not None and abs(actual - target) <= SAMPLE_POSITION_TOLERANCE_MM:
                return actual
            sleep(.4)
        raise RuntimeError("OWIS did not reach the requested position")
    except Exception:
        if str(device.command_inout("stop_axis", axis)) != "0":
            raise RuntimeError("Could not confirm OWIS stopped. Check the stage before continuing.")
        raise


def install_spectral_reference_route(api, proxy, calibration_for):
    run = None
    fields = {"action", "token", "key", "water_mm", "operator_confirmed"}

    @api.pump_probe_vd2_api.post("/spectral-reference/sample-position")
    @api._serialized_vd2_mutation
    def reference_sample_position():
        move_fields = {"target_mm", "expected_mm", "faraday_closed"}
        payload, rejected = api._mutation_payload(move_fields)
        if rejected is not None:
            return rejected
        target, expected = payload.get("target_mm"), payload.get("expected_mm")
        if payload.get("faraday_closed") is not True or not all(
            type(value) in (float, int) and np.isfinite(value) for value in (target, expected)
        ):
            return jsonify(success=False, error="Confirm Faraday is closed and enter a valid sample position"), 400
        if not api.VD2_COORDINATOR_DEVICE or api._protocol_hardware_phase() not in {"idle", "completed", "failed", "stopped"}:
            return jsonify(success=False, error="Finish the active VD2 measurement before moving the sample"), 409
        try:
            state = json.loads(proxy(api.VD2_COORDINATOR_DEVICE, 5000).command_inout("GetState"))
            if not state.get("prepared") or state.get("dark_checkout") or state.get("phase") not in {"idle", "live", "waiting_for_trigger"}:
                raise ValueError("Prepare VD2 and finish the active acquisition before moving the sample")
            blocked = api._approval_or_response(
                "vd2.spectral_reference.sample_position",
                [api._target(api.OWIS_SAMPLE_DEVICE, command) for command in ("move_axis", "stop_axis")],
                payload, "vd2.spectral_reference.sample_position", move_fields,
            )
            if blocked is not None:
                return blocked
            return jsonify(success=True, position_mm=_move_reference_sample(api, proxy, target, expected))
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 409
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503

    @api.pump_probe_vd2_api.post("/spectral-reference/automatic")
    @api._serialized_vd2_mutation
    def automatic_reference():
        nonlocal run
        payload, rejected = api._mutation_payload(fields)
        if rejected is not None:
            return rejected
        action = payload.get("action")
        if action not in ("dark", "beam", "finish") or payload.get("operator_confirmed") is not True:
            return jsonify(success=False, error="Confirm the operator step first"), 400
        water = payload.get("water_mm")
        if type(water) not in (int, float) or not np.isfinite(water):
            return jsonify(success=False, error="Confirm the water sample position first"), 400
        if not api.VD2_COORDINATOR_DEVICE or api._protocol_hardware_phase() in {"preparing", "acquiring", "saving", "processing"}:
            return jsonify(success=False, error="Finish the active measurement first"), 409
        try:
            coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 5000)
            state = json.loads(coordinator.command_inout("GetState"))
            config = state.get("preview_configuration")
            display = state.get("live_display", {})
            if (state["state"] != "RUNNING" or not state.get("prepared") or state.get("dark_checkout")
                    or not config or not display.get("available") or not display.get("stream_id")
                    or not all(state.get("optics", {}).get(shutter) == "Open" for shutter in
                               ("streak_shutter", "spectrograph_shutter"))):
                raise ValueError("Start calibrated Live in Operate with both camera shutters open")
            values = state["values"]
            normal_gain = int(config["camera"]["mcp_gain"])
            x0, x1, y0, y1, xbin, ybin = config["camera"]["roi"]
            calibration = calibration_for(state, (x1 - x0) // xbin, (y1 - y0) // ybin).get("calibration", {})
            key = calibration.get("reference_calibration_key")
            if not key or key != payload.get("key"):
                raise ValueError("Wait for the current spectral and time calibration")
            signature = (key, background_key(state), display["stream_id"], water)
            if action != "dark" and (run is None or run.token != payload.get("token")
                                     or run.expires < monotonic() or run.signature != signature):
                raise ValueError("Reference session expired or camera settings changed. Restart detection.")
            sample = api._owis_sample_stage_state()
            position = sample.get("position_mm")
            if (sample.get("error") or sample.get("state") != "ON" or sample.get("axis_state") != "ON"
                    or not isinstance(position, (int, float)) or not np.isfinite(position)
                    or abs(position - water) > SAMPLE_POSITION_TOLERANCE_MM):
                raise ValueError("OWIS is no longer at the verified water position")
            ccd = proxy(api.VD2_COORDINATOR_CCD, 5000)
            if action == "finish":
                if run.pulse is None:
                    raise ValueError("Detect the electron arrival first")
                arrival, band = run.pulse
                light = collect_background(ccd)
                start, stop = reference_window(light, run.normal_dark, calibration["wavelengths"], band, arrival)
                result = dict(key=key, start=start, stop=stop, arrival_row=arrival,
                              arrival_us=float(calibration["timedelays"][arrival]),
                              wavelength_min_nm=band[0], wavelength_max_nm=band[1])
                run = None
                return jsonify(success=True, **result)

            from pump_probe_v0_api import v0_uses_dg645

            lamp = api._flash_lamp
            if not lamp.target or v0_uses_dg645(api.DG645_DEVICE):
                raise ValueError("Flash lamp control is unavailable for VD2")
            limit = int(values.get("live_mcp_gain_max", 0))
            if limit < 30:
                raise ValueError("The configured Live II-Gain limit is below 30")
            gain = 35 if limit >= 35 else 30
            if not api._zaber_at_flash_lamp(api._zaber_stage_state()):
                raise ValueError("Select the Flash lamp Zaber preset in Delay Lines before continuing")
            blocked = api._approval_or_response(
                "vd2.spectral_reference.automatic",
                [api._target(lamp.target, "BLOCK"), api._target(api.VD2_COORDINATOR_DEVICE, "SetMcpGain"),
                 api._target(api.VD2_COORDINATOR_DEVICE, "StopLive")],
                payload, "vd2.spectral_reference.automatic", fields,
            )
            if blocked is not None:
                return blocked
            with lamp.recording() as permission:
                if permission.check(refresh=True).relay_requested is not False:
                    raise RuntimeError("Flash lamp gate did not confirm BLOCK")
                if action == "dark":
                    normal_dark = collect_background(ccd)
                    dark = _mean_at_gain(coordinator, ccd, gain, normal_gain) if gain != normal_gain else normal_dark
                    run = _ReferenceRun(uuid4().hex, monotonic() + 300, signature, normal_dark, gain, dark)
                    return jsonify(success=True, token=run.token, gain=gain)
                run.pulse = None
                beam = _mean_at_gain(coordinator, ccd, run.gain, normal_gain)
                run.pulse = detect_cherenkov(beam, run.dark, calibration["wavelengths"])
                run.expires = monotonic() + 300
                arrival, band = run.pulse
                return jsonify(success=True, arrival_row=arrival, arrival_us=float(calibration["timedelays"][arrival]),
                               wavelength_min_nm=band[0], wavelength_max_nm=band[1])
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 409
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503
