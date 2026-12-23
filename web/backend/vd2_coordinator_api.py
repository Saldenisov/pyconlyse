"""Opt-in Web lifecycle and Live routes backed by the VD2 Tango coordinator."""

from contextlib import nullcontext
import json
import math
from time import monotonic

from flask import jsonify, request

from DeviceServers.instruments.dg645.vd2_timing import uses_flash_lamp
from web.backend.vd2_coordinator_contract import (
    ADJUSTMENT_CONFLICTS as ADJUSTMENT_CONFLICTS,
    HEAD_COMMAND_CHOICES, LIVE_COMMANDS, PARAMETERS, PREVIEW_ADJUSTMENTS,
    adjustment_conflict, camera_backend, camera_device as camera_device, exposure_ms as exposure_ms,
    command_arguments, status_payload,
)
from web.backend.vd2_coordinator_lifecycle import LifecycleRequest, run_lifecycle
from web.backend.vd2_coordinator_preview import PREVIEW_HEADER as PREVIEW_HEADER, install_preview
from web.backend.vd2_preview_wire import PREVIEW_MEDIA_TYPE as PREVIEW_MEDIA_TYPE, PREVIEW_PNG_TYPE as PREVIEW_PNG_TYPE


def install_vd2_coordinator_routes(api):
    routes = api.pump_probe_vd2_api

    def status(coordinator, *, refresh=False):
        state = None
        if refresh:
            # Current DS_VD2 returns GetState after reading Kymera and DG645.
            # Older servers may only acknowledge the command. Do not retry
            # the refresh or hide failures from the command itself.
            reply = coordinator.command_inout("RefreshInstrumentValues")
            try:
                snapshot = json.loads(reply)
            except (TypeError, ValueError):
                snapshot = None
            if isinstance(snapshot, dict) and {
                "state", "phase", "time_range", "error", "frames", "prepared", "trigger_rate_hz"
            } <= snapshot.keys():
                state = snapshot
        if state is None:
            state = json.loads(coordinator.command_inout("GetState"))
        return status_payload(state, api.VD2_COORDINATOR_DEVICE, api.tango_optics.VD2_GRATING_BLAZE_NM)

    def proxy(name, timeout):
        device = api.DeviceProxy(name)
        device.set_timeout_millis(timeout)
        return device

    from web.backend.vd2_reconnect import install_reconnect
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

    preview, clear_preview = install_preview(api, proxy, status, lambda: monotonic())

    @api._serialized_vd2_mutation
    def mutate(command, converter=None, channel=None):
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
            args = command_arguments(command, converter, channel, payload)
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
        stopped = False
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
                stopped = command == "StopLive"
            except Exception as exc:
                conflict = adjustment_conflict(exc)
                if conflict:
                    return jsonify(success=False, error=conflict), 409
                raise
            finally:
                clear_preview(stopped=stopped)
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
        fields = {"restore_id", "restore_mode", "camera_backend", "prepare_scope"} if prepare and not authorization_required else set()
        payload, rejected = api._mutation_payload(fields)
        if rejected is not None:
            return rejected
        if authorization_required:
            return api._exact_plan_required()
        try:
            options = LifecycleRequest.parse(prepare, payload, fields)
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 400

        def action(steps):
            return run_lifecycle(api, proxy, status, clear_preview, steps, options)

        operation = "prepare" if prepare else "shutdown"
        if request.args.get("background") == "1":
            return api._start_lifecycle(operation, action, intent=options.intent())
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
                                                      "prepare_scope_available": True, "dark_checkout_available": True})
            if (request.method, path) in {
                ("GET", "/state"), ("POST", "/refresh"), ("GET", "/runtime/state"), ("GET", "/preview")
            }:
                if operation_in_progress():
                    return deferred(path)
                try:
                    if path == "/preview":
                        return preview()
                    coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 5000)
                    if path == "/runtime/state":
                        return jsonify(success=True, readout_backend="tango", hpdta_running=False,
                                       remoteex_running=False, device=status(coordinator))
                    return jsonify(status(coordinator, refresh=path == "/refresh"))
                except Exception as exc:
                    if api.camera_serialization_timeout(exc):
                        return deferred(path)
                    raise
        except Exception as exc:
            return jsonify(success=False, error=api._control_error(exc)), 503
        return None
