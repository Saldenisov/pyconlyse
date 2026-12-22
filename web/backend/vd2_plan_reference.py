"""Operator-confirmed Cherenkov timing on the actual sample, using 5 Hz Live."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from threading import Event
from time import monotonic, sleep

from flask import jsonify
import numpy as np

from DeviceServers.instruments.dg645.vd2_timing import timing_for_range, uses_flash_lamp
from vd2_cherenkov import (
    MAX_AUTO_GAIN, TARGET_COUNTS, detect_in_calibration, detector_image, gains_for_beam,
    lamp_counts, lamp_reference, next_delay, save_trace,
)
from vd2_direct_recording import (
    recording_axes, recording_time_profile, reference_calibration_key, require_paired_operate,
)
from vd2_measurement_protocol import Vd2MeasurementProtocol, Vd2ProtocolError
from web.backend.vd2_live_od import collect_background, background_key


@dataclass
class Session:
    spec: dict
    root: Path
    token: str
    expires: float = 0
    stage: str = "dark"
    signature: str | None = None
    key: str | None = None
    dark: dict = field(default_factory=dict)
    captures: list = field(default_factory=list)
    stop: Event = field(default_factory=Event)
    result: dict | None = None
    new_e: str | None = None
    original_gain: int | None = None
    chosen: int | None = None
    light: np.ndarray | None = None
    levels: list = field(default_factory=list)

    def check(self):
        if self.stop.is_set():
            raise ValueError("Sample reference stopped. Close Faraday.")


def _position(api, spec):
    stage = api._owis_sample_stage_state()
    actual = stage.get("position_mm")
    if (stage.get("error") or stage.get("state") != "ON" or stage.get("axis_state") != "ON"
            or type(actual) not in (float, int) or not np.isfinite(actual) or abs(actual - spec["mm"]) > .02):
        raise ValueError("Sample position changed. Check OWIS before continuing.")


def _validate_optics(optics, spec):
    wavelength = optics.get("wavelength_nm")
    if (optics.get("grating", optics.get("grating_index")) != spec["grating"]
            or type(wavelength) not in (float, int) or not np.isfinite(wavelength)
            or abs(wavelength - spec["wavelength_nm"]) > 1e-5):
        raise ValueError("Kymera grating or wavelength changed. Review the measurement plan.")


def _validate(spec):
    from treatment_api import _ensure_within_allowed_root

    if (set(spec) != {"output_root", "sample", "mm", "gain", "automatic", "time_range",
                      "grating", "wavelength_nm", "fluorescence"}
            or any(type(spec[k]) not in (int, float) or not np.isfinite(spec[k]) for k in ("mm", "wavelength_nm"))
            or type(spec["grating"]) is not int or spec["grating"] not in (1, 2, 3)
            or type(spec["automatic"]) is not bool or type(spec["fluorescence"]) is not bool
            or spec["fluorescence"] and spec["automatic"]
            or not isinstance(spec["sample"], str) or not isinstance(spec["time_range"], str)
            or not isinstance(spec["output_root"], str)):
        raise ValueError("Invalid sample reference settings")
    sweep = spec["time_range"]
    if not uses_flash_lamp(sweep) or timing_for_range(sweep).time_range != sweep:
        raise ValueError("Select a calibrated flash sweep of 5 us or less")
    recording_time_profile(sweep)
    req = Vd2MeasurementProtocol._build_request("BRUIT", 2, spec["output_root"], spec["sample"],
                                               expected_mcp_gain=spec["gain"])
    if req.run_name != spec["sample"] or type(spec["gain"]) is not int:
        raise ValueError("Select a valid sample and II-Gain")
    root = Path(_ensure_within_allowed_root(req.output_root)).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Select an existing project folder")
    return root


def _state(device):
    return json.loads(device.command_inout("GetState"))


def _live(device, run):
    deadline = monotonic() + 6
    while True:
        run.check()
        state = _state(device)
        if state.get("state") != "RUNNING" or monotonic() > deadline:
            raise ValueError("No verified Live frames. Check the external trigger.")
        config = state.get("preview_configuration")
        if config:
            break
        sleep(.1)
    values = state["values"]
    if (not state.get("accelerator_sync") or state.get("dark_checkout")
            or values.get("delay_burst_mode") != "Off" or values.get("delay_trigger_mode") != "Ext. rising"
            or values.get("streak_mode") != "Operate" or values.get("gate_mode") != "Normal"
            or values.get("streak_trigger_mode") != "Single"
            or config["time_range"] != run.spec["time_range"]
            or any(state["optics"].get(k) != "Open" for k in ("streak_shutter", "spectrograph_shutter"))):
        raise ValueError("Verify external 5 Hz Live in Operate with normal gate and open shutters")
    _validate_optics(config["optics"], run.spec)
    return state


def _mean(device, ccd, run, permission, gain, shape, *, illuminated=False):
    run.check()
    if permission.check(refresh=True).relay_requested is not illuminated:
        raise ValueError("Lamp gate changed. Check BLOCK and Faraday.")
    if int(device.command_inout("SetMcpGain", gain)) != gain:
        raise ValueError("II-Gain did not verify")
    image = detector_image(collect_background(ccd, checkpoint=run.check), shape)
    run.check()
    if permission.check(refresh=True).relay_requested is not illuminated:
        raise ValueError("Lamp gate changed during exposure")
    config = _live(device, run)["preview_configuration"]
    if (config["camera"]["mcp_gain"] != gain or
            reference_calibration_key(recording_axes(config), config) != run.key):
        raise ValueError("Camera gain or timing changed during exposure")
    return image


def _record(run, device, ccd, permission):
    state = _live(device, run)
    config = state["preview_configuration"]
    if config["camera"]["mcp_gain"] != 0:
        raise ValueError("Live did not start at zero II-Gain")
    signature = background_key(state)
    axes = recording_axes(config)
    wave, _, columns = axes[1]
    times = axes[2]
    shape = (len(times), len(wave))
    key = reference_calibration_key(axes, config)
    if run.signature is not None and (run.signature != signature or run.key != key):
        raise ValueError("Timing, camera or optics changed. Restart sample reference.")
    run.signature = signature
    limit = int(state["values"]["live_mcp_gain_max"])
    if run.spec["gain"] > limit and not run.spec["automatic"]:
        raise ValueError("Selected measurement gain exceeds the camera limit")
    if run.stage == "shift":
        # SetDelay preserves the T0 reference and verifies the actual DG645 register.
        run.check()
        actual = device.command_inout("SetDelay", ["e", run.new_e])
        if abs(float(actual) - float(run.new_e)) > 5e-12:
            raise ValueError("DG645 E did not verify")
        config = _live(device, run)["preview_configuration"]
        timing = config["dg_delay_seconds"]
        if (abs(timing["e"] - float(run.new_e)) > 5e-12
                or timing["a"] != state["preview_configuration"]["dg_delay_seconds"]["a"]):
            raise ValueError("Unexpected DG645 delay after changing E")
        key = reference_calibration_key(axes, config)
    run.key = key

    def mean(gain, lit=False):
        return _mean(device, ccd, run, permission, gain, shape, illuminated=lit)

    if run.stage in ("dark", "shift"):
        run.dark = {gain: mean(gain) for gain in gains_for_beam(limit)}
        run.stage = "beam"
        return {}
    if run.stage == "beam":
        for gain, dark in run.dark.items():
            beam = mean(gain)
            try:
                arrival, band = detect_in_calibration(beam, dark, wave, columns)
            except ValueError as exc:
                if not str(exc).startswith(("No clear Cherenkov", "Could not measure a continuous")):
                    raise
                continue
            break
        else:
            raise ValueError("No clear Cherenkov pulse at the verified gain limit. Check Faraday and timing.")
        delay = config["dg_delay_seconds"]["e"]
        run.new_e = next_delay(times, arrival, delay)
        if run.new_e and run.captures:
            raise ValueError(f"E is now {delay * 1e6:.6f} us. Only {arrival} rows precede the pulse. Check timing.")
        info = dict(gain=gain, arrival_row=arrival, arrival_us=float(times[arrival]), band_nm=band,
                    delay_e_s=delay, key=key, proposed_e_s=run.new_e)
        capture_config = _live(device, run)["preview_configuration"]
        run.captures.append(dict(wavelengths=wave, timedelays=times, dark=dark, beam=beam,
                                 configuration=capture_config, result=info))
        run.dark.clear()
        run.stage = "shift" if run.new_e else "finish"
        return info
    trace = run.captures[-1]
    pulse = trace["result"]
    if run.stage == "lamp_dark":
        dark = mean(run.chosen)
        trace.update(light=run.light, lamp_dark=dark)
        window = lamp_reference(run.light, dark, wave, (pulse["arrival_row"], pulse["band_nm"]))
        return _finish(run, run.chosen, window, run.levels)
    automatic = run.spec["automatic"]
    chosen = run.spec["gain"]
    window = None
    levels = []
    if not run.spec["fluorescence"]:
        # Light remains blocked until the operator explicitly confirms closed Faraday.
        maximum = min(MAX_AUTO_GAIN, limit)
        candidates = sorted({*range(0, maximum + 1, 5), maximum}) if automatic else [chosen]
        dark = mean(0 if automatic else chosen)
        run.check()
        permission.enable()
        for gain in candidates:
            light = mean(gain, True)
            counts = lamp_counts(light, wave, pulse["band_nm"])
            levels.append(dict(gain=gain, counts=counts))
            if not automatic or counts > TARGET_COUNTS:
                chosen = gain
                break
        else:
            raise ValueError("Lamp did not exceed 10000 counts at the Auto gain limit. Check illumination.")
        # The final matched dark is acquired with the gate blocked in a separate step when needed.
        if automatic and chosen:
            run.light = light
            run.chosen = chosen
            run.levels = levels
            run.stage = "lamp_dark"
            return dict(gain=chosen, counts=counts)
        trace.update(light=light, lamp_dark=dark)
        window = lamp_reference(light, dark, wave, (pulse["arrival_row"], pulse["band_nm"]))
    return _finish(run, chosen, window, levels)


def _finish(run, gain, window, levels):
    info = dict(time_range=run.spec["time_range"], position_mm=run.spec["mm"], gain=gain,
                lamp_metric="p99_counts_in_cherenkov_band", lamp_target=TARGET_COUNTS if run.spec["automatic"] else None,
                camera_key=run.signature, grating=run.spec["grating"], wavelength_nm=run.spec["wavelength_nm"],
                automatic=run.spec["automatic"], lamp_levels=levels, reference=window,
                pulse=run.captures[-1]["result"], key=run.key, completed_at=datetime.now(timezone.utc).isoformat())
    run.stage = "ready"
    return info


def _run_step(api, proxy, run):
    from pump_probe_v0_api import v0_uses_dg645

    spec = run.spec
    if not api._flash_lamp.target or v0_uses_dg645(api.DG645_DEVICE):
        raise ValueError("VD2 flash interlock or DG645 is unavailable")
    if not api._zaber_at_flash_lamp(api._zaber_stage_state()):
        raise ValueError("Verify the Flash lamp Zaber preset first")
    _position(api, spec)
    device = proxy(api.VD2_COORDINATOR_DEVICE, 85000)
    ccd = proxy(api.VD2_COORDINATOR_CCD, 5000)
    state = _state(device)
    require_paired_operate(state)
    if (not state.get("prepared") or not state.get("accelerator_sync") or state.get("dark_checkout")
            or not uses_flash_lamp(state["time_range"]) or not state.get("timing_profile", {}).get("ready")
            or state.get("values", {}).get("recording_head_profile")):
        raise ValueError("Prepare standard VD2 in Operate with external sync and a flash sweep first")
    _validate_optics(state["optics"], spec)
    gain = state["operating_mcp_gain"]
    if type(gain) is not int:
        raise ValueError("No verified operating II-Gain")
    if run.original_gain is None:
        run.original_gain = gain
    elif gain != run.original_gain or state["time_range"] != spec["time_range"]:
        raise ValueError("Settings changed during sample reference")
    live = state["state"] == "RUNNING" and state["phase"] in ("live", "waiting_for_trigger")
    if not (live and run.stage == "dark") and (state["state"], state["phase"]) != ("ON", "idle"):
        raise ValueError("VD2 camera is in use")
    run.check()
    with api._flash_lamp.recording() as permission:
        if not permission or permission.check(refresh=True).relay_requested is not False:
            raise ValueError("Flash BLOCK was not confirmed")
        if live:
            device.command_inout("StopLive")
        if state["time_range"] != spec["time_range"]:
            if device.command_inout("SetTimeRange", spec["time_range"]) != spec["time_range"]:
                raise ValueError("Sweep readback failed")
        if device.command_inout("SetOperatingMcpGain", 0) != 0:
            raise ValueError("Could not verify zero II-Gain before starting Live")
        try:
            run.check()
            device.command_inout("StartAlignmentWithShutters")
            result = _record(run, device, ccd, permission)
            _position(api, spec)
        finally:
            device.command_inout("StopLive")
            if device.command_inout("SetOperatingMcpGain", gain) != gain:
                raise ValueError("Verify operating II-Gain after sample reference")
    return result


def install_plan_reference(api, proxy):
    active = None
    fields = {"token", "spec", "action", "operator_confirmed"}

    def get_reference(token, root, name, gain, fluorescence=False):
        run = active
        if (not run or run.token != token or run.stage != "ready" or not run.result or run.expires < monotonic()
                or run.stop.is_set() or run.root != Path(root).resolve() or name != run.spec["sample"]
                or run.spec["fluorescence"] != fluorescence or run.result["gain"] != gain):
            raise Vd2ProtocolError("Missing or stale sample Cherenkov record. Review the plan.")
        _position(api, run.spec)
        return run.result.copy()

    api._sample_reference_for = get_reference

    @api.pump_probe_vd2_api.post("/spectral-reference/sample/cancel")
    def cancel_reference():
        payload, rejected = api._mutation_payload({"token"})
        if rejected is not None:
            return rejected
        run = active
        if run and run.token == payload.get("token"):
            run.stop.set()
        return jsonify(success=True)

    @api.pump_probe_vd2_api.post("/spectral-reference/sample")
    @api._serialized_vd2_mutation
    def sample_reference():
        nonlocal active
        payload, rejected = api._mutation_payload(fields)
        if rejected is not None:
            return rejected
        action, token, spec = payload.get("action"), payload.get("token"), payload.get("spec")
        if (set(payload) != fields or not isinstance(spec, dict) or payload.get("operator_confirmed") is not True
                or not isinstance(token, str) or len(token) != 32 or any(ch not in "0123456789abcdef" for ch in token)
                or action not in ("dark", "beam", "shift", "finish", "lamp_dark")):
            return jsonify(success=False, error="Confirm the sample reference step first"), 400
        if not api.VD2_COORDINATOR_DEVICE or api._protocol_hardware_phase() not in ("idle", "completed", "failed", "stopped"):
            return jsonify(success=False, error="Finish the current VD2 measurement first"), 409
        try:
            root = _validate(spec)
            run = active
            if action == "dark":
                if run and run.expires >= monotonic() and not run.stop.is_set() and run.stage != "ready":
                    raise ValueError("Another sample reference is active")
                run = Session(spec, root, token)
            elif (not run or run.stage != action or run.token != token or run.expires < monotonic()
                  or run.spec != spec or run.root != root):
                raise ValueError("Sample reference changed or expired. Close Faraday and restart.")
            commands = ["SetOperatingMcpGain", "StartAlignmentWithShutters", "SetMcpGain", "StopLive"]
            if action == "dark":
                commands.append("SetTimeRange")
            if action == "shift":
                commands.append("SetDelay")
            targets = [api._target(api.VD2_COORDINATOR_DEVICE, cmd) for cmd in commands]
            targets.append(api._target(api.VD2_COORDINATOR_CCD, "ReadOpticalDensityFrames"))
            targets.append(api._target(api._flash_lamp.target, "BLOCK"))
            if action == "finish" and not spec["fluorescence"]:
                targets.extend([api._target(api._flash_lamp.target, cmd) for cmd in ("ARM", "BLOCK")])
            blocked = api._approval_or_response("vd2.sample_reference", targets, payload,
                                                "vd2.sample_reference", fields)
            if blocked is not None:
                return blocked
            active = run
            try:
                result = _run_step(api, proxy, run)
                run.check()
                # Publish only after StopLive and the flash interlock have completed.
                if run.stage == "ready":
                    result = run.result = save_trace(root, spec["sample"], run.captures, result)
                    run.captures.clear()
                    run.light = None
                run.expires = monotonic() + 600
            except Exception as exc:
                run.stop.set()
                if run.captures and run.stage != "ready":
                    # Preserve the measured beam even if subsequent lamp fitting fails.
                    partial = dict(status="incomplete", time_range=spec["time_range"],
                                   position_mm=spec["mm"], pulse=run.captures[-1]["result"])
                    try:
                        saved = save_trace(root, spec["sample"], run.captures, partial)
                    except Exception as save_error:
                        raise RuntimeError(f"{exc}. Could not save partial Cherenkov: {save_error}") from exc
                    raise ValueError(f"{exc}. Partial Cherenkov saved to {saved['path']}") from exc
                raise
            return jsonify(success=True, stage=run.stage, result=result)
        except (ValueError, Vd2ProtocolError) as exc:
            return jsonify(success=False, error=str(exc)), 409
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503
