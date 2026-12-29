"""HTTP integration for the managed VD2 paired measurement."""
from dataclasses import asdict, replace
import json

from flask import jsonify

from DeviceServers.instruments.dg645.vd2_timing import ACCELERATOR_TRIGGER_SOURCE, uses_flash_lamp
from vd2_direct_recording import recording_axes, recording_time_profile, require_paired_operate, verify_reference_calibration
from vd2_measurement_protocol import Vd2ProtocolError
from vd2_sample_notes import note_metadata
from vd2_paired_request import PairedRequest, TRIGGER_SOURCES, target_error


START_FIELDS = {
    "output_root", "sample_name", "reuse_bruit", "mode", "first_map_with_electrons",
    "pair_limit", "target_mod", "trigger_source", "roi", "band", "method", "photodiode_mode", "sam_surface_percent",
    "sample_description",
}


def accelerator_trigger(payload):
    source = next(name for name, value in TRIGGER_SOURCES.items() if value == ACCELERATOR_TRIGGER_SOURCE)
    if payload.get("trigger_source", source) != source:
        raise ValueError("Standard VD2 uses the Elyse accelerator trigger")
    return {"photodiode_mode": "auto", **payload, "trigger_source": source}


def install_paired_routes(api):
    blueprint = api.pump_probe_vd2_api

    @blueprint.get("/paired/measurement/request/<request_id>")
    def measurement_request_status(request_id):
        return api._start_receipts.lookup("paired", request_id)

    @blueprint.post("/paired/measurement/start")
    @api._serialized_vd2_mutation
    @api._start_receipts.track("paired")
    def measurement_start():
        from treatment_api import _ensure_within_allowed_root

        fields = START_FIELDS | {
            "bruit_frames", "measure_bruit", "reference_calibration_key", "expected_mcp_gain", "cherenkov_token"}
        raw = api.request.get_json(silent=True)
        if isinstance(raw, dict) and "request_id" in raw:
            fields.add("request_id")
        payload, rejected = api._mutation_payload(fields)
        if rejected is not None:
            return rejected
        if api.authorization_required():
            return api._exact_plan_required()
        if not api.VD2_COORDINATOR_DEVICE:
            return jsonify(success=False, error="10 Hz measurement requires Direct Tango"), 409
        try:
            if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving", "processing"}:
                raise Vd2ProtocolError("Another VD2 acquisition owns the camera")
            key = payload.get("reference_calibration_key")
            if not isinstance(key, str) or len(key) != 64 or any(char not in "0123456789abcdef" for char in key):
                raise Vd2ProtocolError("Confirm the spectral reference in Live before starting 10 Hz measurement")
            plan = PairedRequest.from_payload(accelerator_trigger(payload), _ensure_within_allowed_root)
            if plan.band is None or plan.band.monitor_rows - plan.band.monitor_start < 2:
                raise Vd2ProtocolError("The spectral reference needs at least two time rows")
            if "cherenkov_token" in payload:
                trace = api._sample_reference_for(payload["cherenkov_token"], plan.output_root,
                                                  plan.sample_name, plan.expected_mcp_gain)
                if key != trace["key"] or asdict(plan.band) != trace["reference"]:
                    raise Vd2ProtocolError("The spectral reference differs from the measured Cherenkov window")
                plan = replace(plan, cherenkov=trace)
            coordinator = api.DeviceProxy(api.VD2_COORDINATOR_DEVICE)
            coordinator.set_timeout_millis(5000)
            state = json.loads(coordinator.GetState())
            require_paired_operate(state)
            if plan.expected_mcp_gain is not None and state.get("operating_mcp_gain") != plan.expected_mcp_gain:
                raise Vd2ProtocolError("Planned II-Gain changed. Check VD2 before continuing.")
            configuration = state.get("preview_configuration")
            if configuration:
                verify_reference_calibration(recording_axes(configuration), configuration, key)
            time_range = state["time_range"]
            recording_time_profile(time_range)
            flash = uses_flash_lamp(time_range)
            if flash and not api._flash_lamp.target:
                raise ValueError("10 Hz flash-lamp measurement requires the verified flash-lamp interlock")
            measurement = api._paired_measurement.start(
                api, replace(plan, native_sequence=False, reference_calibration_key=key),
                payload.get("bruit_frames"), payload.get("measure_bruit", True), park_lamp_for_bruit=not flash,
                request_id=payload.get("request_id"),
            )
            return jsonify(success=True, measurement=measurement), 202
        except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
            return jsonify(success=False, error=str(exc)), 409

    @blueprint.post("/paired/measurement/bruit")
    @api._serialized_vd2_mutation
    def measurement_bruit():
        payload, rejected = api._mutation_payload({"job_id", "light_blocked"})
        if rejected is not None:
            return rejected
        if api.authorization_required():
            return api._exact_plan_required()
        try:
            if payload.get("light_blocked") is not True:
                raise Vd2ProtocolError("Physically block the light and confirm before recording Bruit")
            measurement = api._paired_measurement.confirm_bruit_block(api, payload.get("job_id"))
            return jsonify(success=True, measurement=measurement), 202
        except (TypeError, ValueError, OSError, RuntimeError) as exc:
            return jsonify(success=False, error=str(exc)), 409

    @blueprint.post("/paired/measurement/confirm")
    @api._serialized_vd2_mutation
    def measurement_confirm():
        payload, rejected = api._mutation_payload({"job_id", "faraday_open", "light_restored"})
        if rejected is not None:
            return rejected
        if api.authorization_required():
            return api._exact_plan_required()
        try:
            if payload.get("faraday_open") is not True:
                raise Vd2ProtocolError("Confirm that Faraday is open before starting ABS/BASE")
            measurement, paired = api._paired_measurement.confirm(
                api, payload.get("job_id"), light_restored=payload.get("light_restored")
            )
            return jsonify(success=True, measurement=measurement, paired=paired), 202
        except (TypeError, ValueError, OSError, RuntimeError) as exc:
            return jsonify(success=False, error=str(exc)), 409

    @blueprint.post("/paired/measurement/acknowledge")
    @api._serialized_vd2_mutation
    def measurement_acknowledge():
        payload, rejected = api._mutation_payload({"job_id", "action"})
        if rejected is not None:
            return rejected
        try:
            api._paired_measurement.status(api._measurement_protocol.status(), api._paired_acquisition.status())
            measurement = api._paired_measurement.acknowledge(payload.get("job_id"), payload.get("action"))
            return jsonify(success=True, measurement=measurement)
        except (TypeError, Vd2ProtocolError) as exc:
            return jsonify(success=False, error=str(exc)), 409

    @blueprint.post("/paired/start")
    @api._serialized_vd2_mutation
    def paired_start():
        from treatment_api import _ensure_within_allowed_root

        payload, blocked = api._mutation_payload(START_FIELDS)
        if blocked is not None:
            return blocked
        direct = api.VD2_COORDINATOR_DEVICE
        if not (direct or api.VD2_CAMERA_ONLY):
            return jsonify(success=False, error="Paired acquisition is unavailable for this camera backend"), 409
        try:
            if direct:
                payload = accelerator_trigger(payload)
            plan = PairedRequest.from_payload(payload, _ensure_within_allowed_root)
            if direct:
                plan = replace(plan, native_sequence=False)
            timing = {"warmup_seconds": 10, "base_rate_hz": 5,
                      "burst_period_s": 0.1, "burst_count": 2,
                      "trigger_source": TRIGGER_SOURCES[plan.trigger_source], "stop_burst": 0}
            commands = ("StartSequence", "SaveCurrentSequence", "StopSequence", "write_attribute:sequence_loops"
                        ) if plan.native_sequence else ("StartPairedLive", "StopPairedLive")
            targets = ([api._target(direct, command) for command in ("ArmPaired", "FirePaired", "StopPaired")]
                       if direct else [api._target(api.DG645_DEVICE, "scpi_write"),
                                       *(api._target(api.STREAK_DEVICE, cmd) for cmd in commands)])
            lamp = getattr(api, "_flash_lamp", None)
            if direct and lamp and lamp.target:
                targets += [api._target(lamp.target, command) for command in ("BLOCK", "ARM", "BLOCK")]
            plan_info = asdict(plan)
            plan_info.update(note_metadata(plan_info.pop("sample_voice", None)))
            blocked = api._approval_or_response(
                "paired.start", targets,
                {**plan_info, "timing": timing}, "vd2.paired.start", START_FIELDS,
            )
            if blocked is not None:
                return blocked
            if api._protocol_hardware_phase() in {"preparing", "acquiring", "saving", "processing"}:
                raise ValueError("Another VD2 acquisition owns the camera")
            state = api._paired_acquisition.start(api, plan)
            return jsonify(success=True, paired=state), 202
        except (KeyError, TypeError, ValueError, OSError, Vd2ProtocolError) as exc:
            return jsonify(success=False, error=str(exc)), 409

    def control_paired(action):
        fields = {"job_id"} if action == "stop" else {"job_id", "target_mod"}
        payload, blocked = api._mutation_payload(fields)
        if blocked is not None:
            return blocked
        try:
            job = payload["job_id"]
            if type(job) is not str or len(job) != 32 or api._paired_acquisition.status().get("job_id") != job:
                raise ValueError("Paired measurement is no longer active")
            target = target_error(payload["target_mod"]) if action == "target" else None
            direct = api.VD2_COORDINATOR_DEVICE
            targets = [api._target(direct, "StopPaired")] if direct else [
                api._target(api.DG645_DEVICE, "scpi_write"), api._target(
                    api.STREAK_DEVICE, "StopSequence" if api._paired_acquisition.status().get("capture") == "sequence"
                    else "StopPairedLive")]
            blocked = api._approval_or_response(
                f"paired.{action}", targets,
                {"job_id": job, **({"target_mod": target} if action == "target" else {})},
                f"vd2.paired.{action}", fields,
            )
            if blocked is not None:
                return blocked
            state = (api._paired_acquisition.stop(job) if action == "stop"
                     else api._paired_acquisition.set_target(job, target))
            return jsonify(success=True, paired=state)
        except (KeyError, ValueError) as exc:
            return jsonify(success=False, error=str(exc)), 409

    @blueprint.post("/paired/stop")
    def paired_stop():
        return control_paired("stop")

    @blueprint.post("/paired/target")
    def paired_target():
        return control_paired("target")
