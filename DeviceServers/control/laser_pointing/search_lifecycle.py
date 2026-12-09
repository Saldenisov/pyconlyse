"""Automatic alignment operations and their verified Stop and restore paths."""

import hashlib
import json
from collections import deque
from time import monotonic
from typing import Dict
from uuid import uuid4

from .alignment_quality import alignment_pass_improved
from .automatic_search import optical_point_group
from .beam_radial import RADIAL_CENTRE_VERSION
from .learned_response import ApertureResidualUnidentified
from .search_configuration import CAPTURE_SEARCH_MODES, DEFAULT_SEARCH_CONFIG, SOURCE_ALIGNMENT_STEPS_PCT


class SearchCancelled(RuntimeError):
    """Raised internally when cancellation occurs during a measurement."""

class AxisStopUnconfirmed(RuntimeError):
    """An OWIS stop failed or the stage did not settle."""

class LaserNotVisible(RuntimeError):
    """Raised when Basler has no valid laser centroid."""


def start_search(controller, configuration="", *, thread_factory):
    with controller._search_lock:
        controller._require_confirmed_axis_stop()
        if controller._search_is_running():
            return -1
        if controller._alignment_pending_reference:
            raise RuntimeError(
                "accept the completed alignment or cancel and restore it "
                "before starting another search"
            )
        if controller._point_application_is_running():
            raise RuntimeError(
                "cannot start automatic search while applying an optical point"
            )
        try:
            config = dict(controller._search_config)
            if str(configuration).strip():
                override = json.loads(str(configuration))
                if not isinstance(override, dict):
                    raise ValueError("search command input must be a JSON object")
                config.update(override)
            config = controller._normalise_search_config(config)
            controller._validate_shape_alignment_layout(config)
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            controller._search_status = f"error: {error}"
            controller.error(controller._search_status)
            return -1

        controller._search_stop.clear()
        controller._search_pause.clear()
        controller.cgc = True
        controller._search_status = "running"
        controller._search_history = []
        controller._source_alignment_stages = []
        controller._search_started_at = monotonic()
        controller._search_session_id = str(uuid4())
        controller._search_initial_state = {}
        controller._restore_on_cancel = True
        controller._pause_active = False
        controller._progress_before_pause = {}
        controller._search_progress = {
            "phase": "starting",
            "config": config,
            "session_id": controller._search_session_id,
            "accepted_reference_revision": len(
                controller._alignment_reference_history
            ),
        }
        controller._search_thread = thread_factory(
            target=controller._automatic_search_worker,
            args=(config,),
            name=f"{controller.device_name}-automatic-search",
            daemon=True,
        )
        controller._record_alignment_event("search_start_requested")
        controller._search_thread.start()
    return 0

def pause_search(controller):
    if not controller._search_is_running() or controller._search_status != "running":
        return -1
    if controller._search_pause.is_set():
        return 0
    controller._search_pause.set()
    controller._search_status = "pausing"
    controller._record_alignment_event("pause_requested")
    return 0

def resume_search(controller):
    if (
        not controller._search_is_running()
        or controller._search_status not in ("pausing", "paused")
        or not controller._search_pause.is_set()
    ):
        return -1
    controller._search_pause.clear()
    controller._search_status = "running"
    controller._record_alignment_event("resume_requested")
    return 0

def stop_and_restore(controller, *, thread_factory):
    controller._require_confirmed_axis_stop()
    if controller._search_status in ("cancelling", "restoring", "cancelling; keeping current"):
        return -1
    controller._restore_on_cancel = True
    if controller._alignment_pending_reference:
        candidate = dict(controller._alignment_pending_reference)
        baseline = candidate.get("initial_state") or controller._search_initial_state
        restore_config = dict(
            candidate.get("search_config") or controller._search_config
        )
        controller._search_session_id = str(candidate.get("session_id", ""))
        controller._search_stop.clear()
        controller._search_pause.clear()
        controller._search_status = "restoring"
        controller._search_thread = thread_factory(
            target=controller._restore_completed_alignment_worker,
            args=(baseline, restore_config),
            name=f"{controller.device_name}-restore-alignment",
            daemon=True,
        )
        controller._record_alignment_event("completed_alignment_rejected")
        controller._search_thread.start()
        return 0
    controller._search_stop.set()
    controller._search_pause.clear()
    controller.cgc = False
    if controller._search_is_running():
        controller._search_status = "cancelling"
        controller._record_alignment_event("cancel_and_restore_requested")
    return 0

def cancel_keep_current(controller, *, thread_factory):
    if controller._search_status in (
        "cancelling",
        "restoring",
        "cancelling; keeping current",
    ):
        return -1
    if getattr(controller, "_unconfirmed_axis_stop", None):
        if controller._search_is_running() or controller._point_application_is_running():
            return -1
        controller._search_status = "cancelling; keeping current"
        controller._search_progress = {
            **controller._search_progress,
            "phase": "cancelling_keep_current",
            "message": "Retrying the OWIS stop and checking position readback",
        }
        controller._point_application_thread = thread_factory(
            target=controller._retry_axis_stop, name=f"{controller.device_name}-stop-axis", daemon=True,
        )
        controller._point_application_thread.start()
        return 0

    controller._restore_on_cancel = False
    if controller._alignment_pending_reference:
        retained_point = str(
            controller._alignment_pending_reference.get("active_point", "")
        )
        controller._clear_pending_reference()
        if retained_point in controller.controller_rules:
            controller._active_point = retained_point
            controller._actuator_initialization_status = {
                "phase": "manual_point_selected",
                "group": optical_point_group(retained_point),
                "point": retained_point,
                "message": (
                    f"Kept {retained_point} after cancelling without restore"
                ),
            }
        controller._search_status = "cancelled; current alignment kept"
        controller._search_progress = {
            **controller._search_progress,
            "phase": "cancelled_keep_current",
            "session_id": controller._search_session_id,
            "message": (
                "Stopped without restoring; current alignment is kept"
            ),
        }
        controller._record_alignment_event(
            "completed_alignment_kept_without_reference"
        )
        return 0
    if not (controller._search_is_running() or controller._point_application_is_running()):
        return -1
    controller.cgc = False
    controller._search_status = "cancelling; keeping current"
    controller._search_progress = {
        **controller._search_progress,
        "phase": "cancelling_keep_current",
        "message": "Stopping the current optical operation",
    }
    controller._search_stop.set()
    controller._search_pause.clear()
    if controller._search_is_running():
        controller._record_alignment_event("cancel_keep_current_requested")
    else:
        controller._record_alignment_event(
            "point_cancel_requested", source="manual", session_id=str(uuid4()),
            point=controller._search_progress.get("point", ""),
        )
    return 0


def _prepare_search(controller, config, capture_mode, source_staged):
    controller._validate_shape_alignment_layout(config)
    controller._alignment_frame_hashes = deque(maxlen=64)
    controller._capture_stage_active = False
    controller._coarse_aperture_specs = {}
    controller._aperture_capture_trace = {}
    controller._search_context_id = None
    controller._learned_context_baseline = None
    stages = controller._point_stages(config)
    controller._validate_camera_verified_roles(config, stages)
    config["_camera_verified_roles_validated"] = True
    controller._prepare_search_axes(stages)
    controller._search_initial_state = controller._capture_alignment_state()
    controller._search_progress = {
        **controller._search_progress,
        "phase": "baseline_captured",
        "initial_state": controller._search_initial_state,
        "message": "Captured pre-search state; starting alignment",
    }
    controller._record_alignment_event(
        "search_started", initial_state=controller._search_initial_state
    )
    controller._prepare_source_aperture(config)
    if capture_mode and not source_staged:
        camera_profile = controller._fresh_camera_values(
            controller.devices[controller.ds_dict["Camera"]], "width", "height", "offsetX", "offsetY",
            "exposure_time", "gain", "center_gravity_threshold",
        )
        source = controller._fresh_position_and_state(
            controller._device_for_role(config["source_aperture_role"])
        )[0]
        fingerprint = {"camera": camera_profile, "source": source,
                       "rules": controller.controller_rules, "objective": config["alignment_objective"],
                       "shape_metric": config.get('shape_metric','none')}
        if config.get("centering_strategy") == "learned_response":
            # The old scalar roundness/pattern heuristic is not a
            # calibration of a signed image-response residual.
            fingerprint.update(strategy="learned_response", centre_model=config["centre_model"],
                               residual=RADIAL_CENTRE_VERSION if config["centre_model"] == "gaussian_radial" else "gaussian_2d_v1")
        if config.get('shape_metric') == 'elliptical_intensity':
            from DeviceServers.control.laser_pointing.beam_elliptical_symmetry import ELLIPTICAL_SYMMETRY_VERSION
            fingerprint['shape_metric_version'] = ELLIPTICAL_SYMMETRY_VERSION
        controller._search_context_id = hashlib.sha256(json.dumps(
            fingerprint, sort_keys=True,
        ).encode()).hexdigest()[:16]
        if config.get("centering_strategy") == "learned_response":
            controller._learned_context_baseline = controller._current_response_environment(config)
    # Route S1/S2 and apply the first optical state before testing beam
    # visibility. A dark camera on the other screen is not a prerequisite
    # for pressing Start; the worker must select its registered route.
    controller._apply_point(stages[0][1][0][1][0], config)
    camera = controller.devices[controller.ds_dict["Camera"]]
    try:
        if not bool(camera.isgrabbing):
            camera.start_grabbing()
    except Exception as error:
        raise RuntimeError(f"could not start camera acquisition: {error}")
    return stages


def _finish_search(controller, config, base_config, results, verification, converged, source_staged):
    restore_point = config["restore_point"]
    if restore_point:
        if restore_point not in controller.controller_rules:
            raise ValueError(f"unknown restore_point {restore_point!r}")
        controller._apply_point(restore_point, config)

    centering_verified = converged
    symmetry_review = any(item.get('score_metric') == 'symmetry_error_pct' for item in results)
    if symmetry_review:
        # A local intensity plateau/budget is not a universal optical
        # quality target. Preserve measured centre verification but
        # leave this experimental result for operator review.
        converged = False

    controller._search_progress = {
        "phase": "finished" if converged else "not_converged",
        "alignment_objective": config.get("alignment_objective", "roundness"),
        "centering_converged": centering_verified if config.get("alignment_objective") == "centering" else None,
        "symmetry_result_requires_review": symmetry_review,
        "ellipticity_passed": (all(v["ellipticity_passed"] for v in verification)
                               if config.get("alignment_objective") == "centering" and verification else None),
        "converged": converged,
        "verification": verification,
        "results": results,
        "session_id": controller._search_session_id,
        "acceptance_required": True,
    }
    controller._raise_if_cancelled()
    candidate = controller._capture_alignment_state()
    if controller._coupled_fast_alignment(config) and centering_verified:
        controller._assert_verified_alignment_mirrors(controller._verified_mirror_pose, config, candidate)
        candidate['verified_mirrors'] = dict(controller._verified_mirror_pose)
    controller._raise_if_cancelled()
    candidate.update({
        "session_id": controller._search_session_id,
        "completed_at_utc": controller._utc_now(),
        "converged": converged,
        "centering_verified": centering_verified,
        "symmetry_result_requires_review": symmetry_review,
        "verification": verification,
        "initial_state": controller._search_initial_state,
        "search_config": {k:v for k,v in base_config.items() if not k.startswith('_')},
        "final_effective_config": dict(config),
    })
    if source_staged:
        candidate["source_stages"] = controller._source_alignment_stages
    controller._store_pending_reference(candidate)
    if converged:
        revision = controller._accept_pending_alignment_reference({
            "client": "automatic-search",
            "automatic": True,
        })
        controller._search_status = "finished"
        controller._search_progress = {
            **controller._search_progress,
            "phase": "finished",
            "acceptance_required": False,
            "accepted_reference_revision": revision,
            "message": (
                f"Reference r{revision} saved automatically"
            ),
        }
        controller._record_alignment_event(
            "search_completed",
            converged=True,
            acceptance_required=False,
            reference_revision=revision,
        )
    else:
        controller._search_status = ("local symmetry result; awaiting operator decision" if symmetry_review
                               else "not converged; awaiting operator decision")
        controller._record_alignment_event(
            "search_completed",
            converged=False,
            acceptance_required=True,
        )


def _handle_cancellation(controller, config, results):
    if controller._restore_on_cancel and not controller._search_initial_state:
        controller._search_status = "cancelled before optical motion"
        controller._search_progress = {
            "phase": "cancelled_before_motion",
            "message": "Startup preparation cancelled before optical motion",
        }
        controller._record_alignment_event("search_cancelled_before_motion")
    elif controller._restore_on_cancel:
        try:
            controller._restore_alignment_state(controller._search_initial_state, config)
        except AxisStopUnconfirmed as error:
            controller._publish_axis_stop_error(error)
        except Exception as restore_error:
            controller._search_progress = {
                "phase": "restore_failed",
                "message": str(restore_error),
                "results": results,
                "session_id": controller._search_session_id,
            }
            controller._search_status = f"restore failed: {restore_error}"
            controller._record_alignment_event(
                "restore_failed", error=str(restore_error)
            )
            controller.error(
                f"Automatic laser-pointing cancellation could not restore "
                f"its initial state: {restore_error}"
            )
    else:
        controller._active_point = ""
        controller._actuator_initialization_status = {
            "phase": "point_application_cancelled",
            "group": 0,
            "message": "Search stopped; select an optical point to use the mounts",
        }
        controller._search_progress = {
            "phase": "cancelled_keep_current",
            "results": results,
            "session_id": controller._search_session_id,
            "message": (
                "Automatic search stopped at the current positions"
            ),
        }
        controller._search_status = "cancelled; current alignment kept"
        controller._record_alignment_event("search_cancelled_keep_current")


def run_automatic_search(controller, config: Dict):
    plateau_config = {**DEFAULT_SEARCH_CONFIG, **config}
    results = []
    verification = []
    journal_started = monotonic()
    controller._write_alignment_journal('search_started', config=config)
    source_staged = config.get("mode") == "source_staged"
    capture_mode = (config.get("mode") in CAPTURE_SEARCH_MODES
                    or (config.get('alignment_objective') == 'centering'
                        and config.get('centering_strategy') == 'learned_response'))
    controller._source_alignment_stages = []
    try:
        stages = _prepare_search(controller, config, capture_mode, source_staged)

        converged = False
        stopped_for_stagnation = False
        completed_passes = 0
        stagnant_passes = 0
        plateau_reference = []
        search_origins = {}
        # Keep the best measured position across motor-step passes. A
        # finer pass can be noisier than a coarse pass; it must not leave
        # the hardware at a demonstrably worse position merely because
        # each bounded search has its own local result object.
        controller._search_stage_bests = {}
        stage_plan = [[stage] for stage in stages] if capture_mode else [stages]
        previous_source = None
        base_config = config
        for stage_index, active_stages in enumerate(stage_plan):
            config = base_config
            stage_name = active_stages[0][0]
            stage_schedules = config.get('stage_step_schedules', {})
            if config.get('mode') == 'capture_staged' and stage_name in stage_schedules:
                schedule = stage_schedules[stage_name]
                config = {**base_config, 'step_schedule': schedule,
                          'initial_step': schedule[0], 'minimum_step': schedule[-1]}
            elif capture_mode and config.get('fast_alignment'):
                schedule = base_config['step_schedule']
                cap_index = {'coarse_check': 0, 'capture': 0, 'medium': 1, 'sensitive': 2}.get(
                    stage_name, stage_index - (1 if source_staged else 0))
                cap = schedule[min(max(cap_index, 0), len(schedule)-1)]
                config = {**base_config, 'step_schedule': [cap]}
            if source_staged and stage_index == 0:
                config = {**config, 'centering_tolerance_px': 10.0}
            if source_staged or controller._coupled_fast_alignment(config):
                stage_name = active_stages[0][0]
                preliminary = (stage_name != 'sensitive' if stage_name in ('coarse_check','capture','medium','sensitive')
                               else stage_index < len(stage_plan)-1)
                config = {**config, "_allow_aperture_clearance": preliminary}
            converged = False
            stopped_for_stagnation = False
            completed_passes = stagnant_passes = 0
            plateau_reference = []
            controller._capture_stage_active = capture_mode
            if controller._capture_stage_active:
                controller._aperture_capture_trace["stage"] = active_stages[0][0]
                config["aperture_samples"] = config["samples"]
            if source_staged:
                stage_name, pairs = active_stages[0]
                stage = {"stage": stage_name, "purpose": "alignment",
                         "target_pct": SOURCE_ALIGNMENT_STEPS_PCT[stage_index],
                         "motor_step_limit": config['step_schedule'][0],
                         "centering_tolerance_px": config['centering_tolerance_px'],
                         "status": "checking_beam"}
                controller._source_alignment_stages.append(stage)
                if not controller._begin_source_stage(stage, pairs[0][1][-1], config, previous_source):
                    controller._search_status = "stopped; beam unavailable at source step"
                    message = f"No usable spot at DM {stage['target_pct']:g}%: {stage['error']}"
                    if stage.get("recovered"):
                        message += f". Spot confirmed again at DM {stage['restored_pct']:g}%"
                    controller._search_progress = {
                        "phase": "stopped_source_beam_unavailable", "converged": False,
                        "verification": verification, "results": results, "acceptance_required": False,
                        "message": message,
                    }
                    controller._record_alignment_event("source_stage_beam_unavailable", source_stage=stage)
                    return
            for cycle in range(1, config["max_cycles"] + 1):
                for motor_step in config["step_schedule"]:
                    for stage_name, point_pairs in active_stages:
                        if source_staged:
                            stage["status"] = "aligning"
                        for group_name, point_pair in point_pairs:
                            controller._raise_if_cancelled()
                            if capture_mode:
                                controller._prepare_capture_interval(group_name, point_pair, config, stage_name)
                            result = controller._optimise_group(
                                group_name,
                                point_pair,
                                stage_name,
                                cycle,
                                float(motor_step),
                                config,
                                search_origins,
                            )
                            results.append(result)
                    # The second mount can affect the first optical plane.
                    # Revisit every sensitive point after the whole pass;
                    # previously good scores cannot prove convergence.
                    verification = controller._verify_search_pairs(active_stages[-1][1], config)
                    controller._search_progress = {
                        "phase": "verifying",
                        "cycle": cycle,
                        "motor_step": motor_step,
                        "points": verification,
                        "results": results,
                    }
                    if verification and all(
                        (item["centering_passed"]
                         if config.get("alignment_objective") == "centering"
                         else item["roundness_error_pct"] <= config["roundness_tolerance_pct"])
                        for item in verification
                    ) and ((source_staged and stage_index < len(stage_plan)-1)
                           or all(item.get("capture_target_reached", True) for item in verification)):
                        converged = True
                        break
                    if verification:
                        completed_passes += 1
                        if alignment_pass_improved(plateau_reference, verification, plateau_config):
                            plateau_reference = verification
                            stagnant_passes = 0
                        else:
                            stagnant_passes += 1
                        centering = plateau_config["alignment_objective"] == "centering"
                        metric = "centering_worst_px" if centering else "roundness_error_pct"
                        unit = "px" if centering else "pct"
                        plateau_limit = plateau_config["stagnation_pass_limit"]
                        verification_error = max(item[metric] for item in verification)
                        reference_error = max(item[metric] for item in plateau_reference)
                        controller._search_progress.update({
                            "completed_passes": completed_passes,
                            "stagnant_passes": stagnant_passes,
                            "stagnation_pass_limit": plateau_limit,
                            "verification_metric": metric,
                            f"verification_error_{unit}": verification_error,
                            f"best_verification_error_{unit}": reference_error,
                            "plateau_reference_error": reference_error,
                        })
                        if stagnant_passes >= plateau_limit:
                            stopped_for_stagnation = True
                            break
                if converged or stopped_for_stagnation:
                    break

            if source_staged:
                # Verify at each measured clipping edge. The preset is a
                # scan floor, which can extinguish even a centred beam.
                stage.update(status="verified" if converged else "not_converged",
                             verification=verification)
                previous_source = stage["actual_pct"]
            # Both planes must pass before tightening the next stage.
            if not converged:
                break

        if stopped_for_stagnation:
            controller._search_status = ("finished; no centering improvement" if config.get("alignment_objective") == "centering"
                                   else "finished; no roundness improvement")
            controller._search_progress = {
                **controller._search_progress,
                "phase": "stopped_no_improvement",
                "converged": False,
                "verification": verification,
                "results": results,
                "session_id": controller._search_session_id,
                "acceptance_required": False,
                "current_alignment_kept": True,
                "message": (
                    "Stopped after "
                    f"{stagnant_passes} verified passes through both mirrors without "
                    "meaningful improvement; current positions retained"
                ),
            }
            controller._record_alignment_event(
                "search_stopped_no_improvement",
                converged=False,
                completed_passes=completed_passes,
                stagnant_passes=stagnant_passes,
                verification_metric=controller._search_progress['verification_metric'],
                plateau_reference_error=controller._search_progress['plateau_reference_error'],
            )
            return

        _finish_search(controller, config, base_config, results, verification, converged, source_staged)
    except SearchCancelled:
        _handle_cancellation(controller, config, results)
    except AxisStopUnconfirmed as error:
        controller._publish_axis_stop_error(error)
    except ApertureResidualUnidentified as error:
        controller._search_progress = {
            "phase": "geometry_not_identifiable", "beam_visible": True,
            "message": str(error), "results": results,
        }
        controller._search_status = f"geometry not identifiable: {error}"
        controller._record_alignment_event("geometry_not_identifiable", error=str(error), beam_visible=True)
        controller.warn(f"Automatic search stopped without a geometrically identifiable aperture residual: {error}", True)
    except LaserNotVisible as error:
        controller._search_progress = {
            "phase": "laser_not_visible",
            "message": str(error),
            "results": results,
        }
        controller._search_status = f"laser not visible: {error}"
        controller._record_alignment_event(
            "laser_not_visible", error=str(error)
        )
        controller.warn(f"Automatic laser-pointing search stopped: {error}", True)
    except Exception as error:
        controller._search_progress = {
            "phase": "error",
            "message": str(error),
            "results": results,
        }
        controller._search_status = f"error: {error}"
        controller._record_alignment_event("search_failed", error=str(error))
        controller.error(f"Automatic laser-pointing search failed: {error}")
    finally:
        if controller._source_alignment_stages:
            last_stage = controller._source_alignment_stages[-1]
            if last_stage["status"] in ("checking_beam", "aligning", "verifying", "observing"):
                last_stage.update(status="interrupted", end_phase=controller._search_progress.get("phase"))
        controller.cgc = False
        controller._search_pause.clear()
        controller._pause_active = False
        controller._write_alignment_journal('search_finished', outcome=controller._search_status,
            duration_s=monotonic() - journal_started, observations=len(getattr(controller, '_search_history', [])),
            verification=verification)
