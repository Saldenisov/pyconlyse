"""Automatic alignment operations and their verified Stop and restore paths."""

import hashlib
import json
from collections import deque
from time import monotonic
from typing import Dict
from uuid import uuid4

from .automatic_search import optical_point_group
from .beam_metrics import RADIAL_CENTRE_VERSION
from .learned_response import ApertureResidualUnidentified
from .search_configuration import (
    CAPTURE_SEARCH_MODES,
    DEFAULT_SEARCH_CONFIG,
    SOURCE_ALIGNMENT_STEPS_PCT,
)
from .search_schedule import PassProgress, motor_passes, stage_schedules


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


def _start_completed_restore(controller, pending, thread_factory):
    baseline = pending.get("initial_state") or controller._search_initial_state
    config = dict(pending.get("search_config") or controller._search_config)
    session_id = str(pending.get("session_id", ""))
    lock = controller._search_lock

    def restore(baseline, config):
        # Wait for start() to succeed and publish the owner. A delayed target
        # from a failed launch must never act on a retry or a new session.
        with lock:
            if (
                controller._search_thread is not worker
                or controller._alignment_pending_reference is not pending
                or controller._search_session_id != session_id
            ):
                return
        controller._restore_completed_alignment_worker(baseline, config)

    worker = thread_factory(
        target=restore,
        args=(baseline, config),
        name=f"{controller.device_name}-restore-alignment",
        daemon=True,
    )
    worker.start()
    controller._search_thread = worker
    controller._search_session_id = session_id
    controller._restore_on_cancel = True
    controller._search_stop.clear()
    controller._search_pause.clear()
    controller._search_status = "restoring"
    controller._record_alignment_event("completed_alignment_rejected")


def _resolve_pending_alignment(controller, pending, *, restore, thread_factory):
    # Competing decisions must not queue a second restore behind the first.
    lock = controller._search_lock
    if not lock.acquire(blocking=False):
        return -1
    try:
        if (
            controller._alignment_pending_reference is not pending
            or controller._search_is_running()
        ):
            return -1
        if restore:
            _start_completed_restore(controller, pending, thread_factory)
        else:
            _keep_completed_alignment(controller, pending)
        return 0
    finally:
        lock.release()


def stop_and_restore(controller, *, thread_factory):
    controller._require_confirmed_axis_stop()
    if controller._search_status in ("cancelling", "restoring", "cancelling; keeping current"):
        return -1
    # The worker publishes its candidate before automatic acceptance and final
    # readback. A visible candidate alone does not transfer ownership to Stop.
    running = controller._search_is_running()
    pending = controller._alignment_pending_reference
    if running and pending:
        return -1
    if pending:
        return _resolve_pending_alignment(
            controller, pending, restore=True, thread_factory=thread_factory
        )
    controller._restore_on_cancel = True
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
        # Claim the same worker slot as point application. A second Cancel
        # must not create another owner while the first retry is starting.
        with controller._search_lock:
            if (
                not controller._unconfirmed_axis_stop
                or controller._search_is_running()
                or controller._point_application_is_running()
            ):
                return -1
            retry = thread_factory(
                target=controller._retry_axis_stop,
                name=f"{controller.device_name}-stop-axis",
                daemon=True,
            )
            previous_worker = getattr(controller, "_point_application_thread", None)
            previous_status = controller._search_status
            previous_progress = controller._search_progress
            controller._search_status = "cancelling; keeping current"
            controller._search_progress = {
                **previous_progress,
                "phase": "cancelling_keep_current",
                "message": "Retrying the OWIS stop and checking position readback",
            }
            controller._point_application_thread = retry
            try:
                retry.start()
            except Exception:
                # The stop is still unresolved. Leave the slot available for
                # another explicit attempt if the runtime could not start it.
                controller._point_application_thread = previous_worker
                controller._search_status = previous_status
                controller._search_progress = previous_progress
                raise
            return 0

    # Do not discard a candidate still owned by the completing worker.
    running = controller._search_is_running()
    pending = controller._alignment_pending_reference
    if running and pending:
        return -1
    if pending:
        return _resolve_pending_alignment(
            controller, pending, restore=False, thread_factory=thread_factory
        )
    controller._restore_on_cancel = False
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


def _keep_completed_alignment(controller, pending):
    controller._restore_on_cancel = False
    retained_point = str(pending.get("active_point", ""))
    controller._clear_pending_reference()
    if retained_point in controller.controller_rules:
        controller._active_point = retained_point
        controller._actuator_initialization_status = {
            "phase": "manual_point_selected",
            "group": optical_point_group(retained_point),
            "point": retained_point,
            "message": f"Kept {retained_point} after cancelling without restore",
        }
    controller._search_status = "cancelled; current alignment kept"
    controller._search_progress = {
        **controller._search_progress,
        "phase": "cancelled_keep_current",
        "session_id": controller._search_session_id,
        "message": "Stopped without restoring; current alignment is kept",
    }
    controller._record_alignment_event("completed_alignment_kept_without_reference")


def _prepare_search(controller, config, capture_mode, source_staged):
    controller._validate_shape_alignment_layout(config)
    # Load the fitting stack in the worker, before any axis or optical action.
    # An unavailable SciPy must fail preparation, never a measurement mid-move.
    from . import beam_radial  # noqa: F401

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
        progress = None
        search_origins = {}
        # Keep the best measured position across motor-step passes. A
        # finer pass can be noisier than a coarse pass; it must not leave
        # the hardware at a demonstrably worse position merely because
        # each bounded search has its own local result object.
        controller._search_stage_bests = {}
        previous_source = None
        base_config = config
        for plan in stage_schedules(
            stages, capture_mode=capture_mode, source_staged=source_staged
        ):
            config = plan.effective_config(
                base_config, controller._coupled_fast_alignment
            )
            converged = False
            progress = PassProgress(plateau_config)
            controller._capture_stage_active = capture_mode
            if controller._capture_stage_active:
                controller._aperture_capture_trace["stage"] = plan.name
                config["aperture_samples"] = config["samples"]
            if source_staged:
                stage_name, pairs = plan.stages[0]
                stage = {"stage": stage_name, "purpose": "alignment",
                         "target_pct": SOURCE_ALIGNMENT_STEPS_PCT[plan.index],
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
            for cycle, motor_step in motor_passes(config):
                for stage_name, point_pairs in plan.stages:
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
                verification = controller._verify_search_pairs(plan.stages[-1][1], config)
                controller._search_progress = {
                    "phase": "verifying",
                    "cycle": cycle,
                    "motor_step": motor_step,
                    "points": verification,
                    "results": results,
                }
                if plan.converged(verification, config):
                    converged = True
                    break
                if verification:
                    controller._search_progress.update(progress.record(verification))
                    if progress.stopped:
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

        if progress is not None and progress.stopped:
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
                    f"{progress.stagnant} verified passes through both mirrors without "
                    "meaningful improvement; current positions retained"
                ),
            }
            controller._record_alignment_event(
                "search_stopped_no_improvement",
                converged=False,
                completed_passes=progress.completed,
                stagnant_passes=progress.stagnant,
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
