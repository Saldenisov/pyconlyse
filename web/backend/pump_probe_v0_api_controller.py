"""pump probe v0 api controller operations."""

import re
from collections import deque

from pump_probe_v0_api_emulator import bind as _bind_emulator
from pump_probe_v0_api_tango_run import bind as _bind_tango_run
from pump_probe_v0_api_preflight import bind as _bind_preflight
from audit_log import capture_background_activity


def bind(api):
    """Use the owning API module for shared state and dependencies."""
    class PumpProbeV0Controller(_bind_emulator(api), _bind_tango_run(api), _bind_preflight(api)):
        def __init__(self, *, hardware_only=False):
            self._lock = api.threading.RLock()
            self._hardware_only = hardware_only
            self._hardware_config = dict(api.DEFAULT_HARDWARE_CONFIG)
            if self._hardware_only:
                self._hardware_config["control_mode"] = "tango"
            self._sample_position_mm = 0.0
            self._sample_set_position_mm = 0.0
            self._sample_last_motion_update = api.time.monotonic()
            self._live_motion_refresh = None
            self._live_motion_snapshot = None
            self._counter_last_value = None
            self._counter_last_time = None
            self._counter_rate_hz = 0.0
            self._andor_order = None
            self._andor_error = ""
            self._run_writer = None
            self._run_status = "idle"
            self._run_error = ""
            self._run_artifacts = {}
            self._run_output_dir = ""
            self._run_sample_name = ""
            self._run_thread = None
            self._run_activity = None
            self._scan_plan = None
            self._resume_source = None
            self._tango_run_plan = None
            self._tango_stop_event = None
            self._tango_done_event = api.threading.Event()
            self._tango_done_event.set()
            self._tango_stop_status = "stopped"
            self._tango_order_id = None
            self._tango_rejected_cycles = 0
            self._tango_quality_rejected_cycles = 0
            self._tango_cleanup_errors = []
            self._tango_camera_fingerprint = None
            self._tango_reset_requested = False
            self._run_raw_groups = tuple(api.RAW_GROUPS)
            self._settings = {
                "point_count": 100,
                "scan_start_ps": -25.0,
                "delay_step_ps": 1.0,
                "scan_span_ps": 99.0,
                "pulses_per_point": 10,
                "real_zero_ps": 465.0,
                "delay_points_ps": None,
            }
            self._wavelengths = api._linspace(253.2375, 826.3287, api.PIXELS)
            self._rng = api.random.Random()
            self._reset_locked()

        def _control_mode_locked(self):
            return api._clean_control_mode(self._hardware_config.get("control_mode"))

        def _configure_hardware_locked(self, payload):
            raw_config = payload.get("hardware_config") or {}
            if "control_mode" in payload:
                raw_config = {**raw_config, "control_mode": payload.get("control_mode")}
            if raw_config:
                next_config = {**self._hardware_config}
                for key, value in raw_config.items():
                    if key not in api.DEFAULT_HARDWARE_CONFIG:
                        continue
                    if key in ("delay_line_axis", "sample_stage_axis"):
                        next_config[key] = int(value)
                    elif key == "control_mode":
                        next_config[key] = api._clean_control_mode(value)
                        if self._hardware_only and next_config[key] != "tango":
                            raise ValueError("V0 Web requires Tango hardware")
                    else:
                        next_config[key] = str(value)
                self._hardware_config = next_config

        def _reset_locked(self):
            self._running = False
            self._real_time = False
            self._andor_order = None
            self._andor_live_profile = None
            self._andor_live_source = None
            self._andor_live_token = None
            self._andor_last_triplet = None
            self._quality_epoch = api.uuid.uuid4().hex
            self._quality_cycles = deque(maxlen=32)
            self._faraday_closed = True
            self._crystal_position = 0
            self._current_index = 0
            self._pulses_at_point = 0
            self._total_pulses = 0
            self._spectrometer_frames = 0
            now = api.time.monotonic()
            self._last_pulse_update = now
            self._last_motion_update = now
            self._delays = self._make_delays_locked()
            self._position_mm = self._delay_to_mm(self._delays[0])
            self._set_position_mm = self._position_mm
            self._heatmap = [[None for _ in self._wavelengths] for _ in self._delays]
            if self._control_mode_locked() == "tango":
                self._live_od = [None for _ in self._wavelengths]
                self._last_spectra = {
                    key: [None for _ in self._wavelengths]
                    for key in ("reference", "signal", "background")
                }
                self._last_spectra["background_available"] = False
            else:
                self._live_od = self._make_od_row_locked(0, include_signal=False)
                self._last_spectra = self._make_spectra_locked(0, False)


        def _finalize_run_locked(self, status, error=""):
            writer = self._run_writer
            self._running = False
            if writer is None:
                self._run_status = status
                self._run_error = str(error)
                self._record_run_activity_locked()
                return
            try:
                staged = writer.finalize(status=status, error=error)
                recoverable_fault = (status == "fault" and self._control_mode_locked() == "tango"
                                     and not self._tango_cleanup_errors and sum(staged["frame_counts"]) > 0)
                calibration = self._tango_run_plan and self._tango_run_plan.to_dict().get("real_zero_session")
                resumable = (not calibration and (status == "stopped" or recoverable_fault)
                             and staged.get("next_point_index") is not None)
                # Continue creates a new acquisition file from acquired RAW slots.
                # The original run remains an immutable parent artifact.
                self._resume_source = ({
                    "h5_path": staged["h5_path"], "plan": self._scan_plan,
                    "wavelengths": tuple(self._wavelengths),
                    "hardware_config": dict(self._hardware_config),
                    "mode": self._control_mode_locked(), "run_id": staged["run_id"],
                    "frame_counts": list(staged["frame_counts"]),
                    "next_point_index": staged.get("next_point_index"),
                    "next_shot_index": staged.get("next_shot_index"),
                    "profile_fingerprint": staged.get("tango_profile_fingerprint"),
                    "camera_config_fingerprint": self._tango_camera_fingerprint,
                    "diagnostic_dark": bool(self._tango_run_plan and self._tango_run_plan.profile.get("diagnostic_dark")),
                    "tango_profile": self._tango_run_plan.profile if self._tango_run_plan is not None else None,
                    "dg645_sha256": self._tango_run_plan.to_dict()["dg645"]["source_sha256"] if self._tango_run_plan is not None and self._control_mode_locked() == "tango" else None,
                } if resumable else None)
                self._run_artifacts = {
                    "run_id": staged["run_id"],
                    "frame_counts": staged["frame_counts"],
                    "parent_run_id": staged.get("parent_run_id"),
                    "next_point_index": staged.get("next_point_index"),
                    "next_shot_index": staged.get("next_shot_index"),
                    "scan_plan_fingerprint": staged.get("scan_plan_fingerprint"),
                    "raw_layout": staged.get("raw_layout"),
                    "tango_profile_fingerprint": staged.get("tango_profile_fingerprint"),
                }
                for kind in ("h5", "dat", "manifest"):
                    self._run_artifacts[kind] = api._publish_data_file(self._run_output_dir, staged[f"{kind}_path"])
                if staged.get("settings_manifest_path"):
                    self._run_artifacts["settings_manifest"] = api._publish_data_file(
                        self._run_output_dir, staged["settings_manifest_path"])
                self._run_status = status
                self._run_error = str(error)
            except Exception as exc:
                self._resume_source = None
                self._run_status = "fault"
                self._run_error = f"Run storage failed: {exc}"
                self._run_artifacts.setdefault("run_id", writer.run_id)
                self._run_artifacts["retained_h5_path"] = str(writer.h5_path)
                try:
                    writer.close()
                except Exception as close_error:
                    self._run_error += f"; HDF5 close failed: {close_error}"
            finally:
                self._run_writer = None
                self._record_run_activity_locked()

        def _record_run_activity_locked(self):
            audit, self._run_activity = self._run_activity, None
            if audit is not None:
                audit("V0 acquisition", {
                    "run_id": self._run_artifacts.get("run_id") or getattr(self, "_tango_context_id", None),
                    "status": self._run_status, "sample_name": self._run_sample_name,
                    "h5_path": self._run_artifacts.get("h5") or self._run_artifacts.get("retained_h5_path"),
                })


        def configure(self, payload):
            with self._lock:
                if self._run_writer is not None or self._tango_stop_event is not None:
                    raise RuntimeError("Stop the active run before changing scan settings")
                next_settings = api.resolve_scan_settings(self._settings, payload)
                if self._control_mode_locked() != "tango":
                    self._sync_locked()
                    self._sync_sample_stage_locked()
                self._configure_hardware_locked(payload)
                self._settings = next_settings
                old_running = self._running
                old_real_time = self._real_time
                old_faraday = self._faraday_closed
                self._reset_locked()
                self._running = old_running
                self._real_time = old_real_time
                self._faraday_closed = old_faraday
                return self.state()

        def hardware_config(self):
            with self._lock:
                return dict(self._hardware_config)

        def set_running(self, running, payload=None, *, tango_plan=None):
            with self._lock:
                next_running = bool(running)
                payload = payload or {}
                action = payload.get("run_action", "new")
                if action not in {"new", "continue", "overwrite", "cancel"}:
                    raise ValueError("run_action must be new, continue, overwrite, or cancel")
                if self._tango_stop_event is not None:
                    if action == "cancel" or not next_running:
                        self._request_tango_stop_locked("aborted" if action == "cancel" else "stopped")
                        return self.state()
                    raise RuntimeError("Stop the active Tango run and wait for cleanup before starting another")
                if action == "cancel":
                    if self._run_writer is not None:
                        self._finalize_run_locked("aborted", "Cancelled by operator")
                    self._running = False
                    self._real_time = False
                    self._andor_order = None
                    self._resume_source = None
                    if self._run_status == "stopped":
                        self._run_status = "aborted"
                    return self.state()
                if next_running and action in {"continue", "overwrite"} and self._running:
                    raise ValueError("Stop the active run before continuing or replacing it")
                if not next_running:
                    # Clearing the authorized active flag must precede any state
                    # refresh: stopping an active sequence never polls or advances
                    # another camera order.
                    if self._run_writer is not None:
                        self._finalize_run_locked("stopped")
                    self._running = False
                    self._real_time = False
                    self._andor_order = None
                    self._last_pulse_update = api.time.monotonic()
                    return self.state()
                if next_running and self._control_mode_locked() == "emulator":
                    if self._run_writer is None:
                        self._start_audited_run(self._start_emulator_run_locked, payload)
                    return self.state()
                if next_running and self._control_mode_locked() == "tango":
                    if tango_plan is None:
                        raise ValueError("A precomputed authorized Tango RAW plan is required")
                    self._start_audited_run(self._start_tango_run_locked, payload, tango_plan)
                    return self.state()
                self._running = next_running
                if next_running:
                    self._real_time = False
                    if self._control_mode_locked() == "tango":
                        self._sync_locked()
                else:
                    self._real_time = False
                self._last_pulse_update = api.time.monotonic()
                return self.state()

        def _start_audited_run(self, start, *args):
            self._run_activity = capture_background_activity()
            try:
                start(*args)
            except BaseException:
                self._run_activity = None
                raise

        def set_real_time(self, enabled):
            with self._lock:
                if self._tango_stop_event is not None:
                    if enabled:
                        raise RuntimeError("Stop the Tango RAW run before enabling realtime spectra")
                    self._real_time = False
                    return self.state()
                if not enabled and self._control_mode_locked() == "tango":
                    self._real_time = False
                    self._andor_order = None
                    self._last_pulse_update = api.time.monotonic()
                    return self.state()
                self._sync_locked()
                old_real_time = self._real_time
                self._real_time = bool(enabled)
                if self._real_time and self._control_mode_locked() == "tango":
                    if not old_real_time:
                        self._andor_live_profile = None
                        self._andor_live_source = None
                        self._andor_last_triplet = None
                        self._live_od = [None] * len(self._wavelengths)
                        self._last_spectra.pop("phase_status", None)
                        self._last_spectra.pop("sample_detector", None)
                        self._last_spectra["background_available"] = False
                    self._sync_locked()
                self._last_pulse_update = api.time.monotonic()
                return self.state()

        def set_faraday(self, closed):
            with self._lock:
                self._sync_locked()
                self._faraday_closed = bool(closed)
                return self.state()

        def move_stage(self, payload):
            with self._lock:
                if self._running or self._tango_stop_event is not None:
                    raise RuntimeError("Stop the active run before moving the delay stage")
                self._sync_locked()
                if self._control_mode_locked() == "tango":
                    position = float(payload.get("position_mm", self._set_position_mm))
                    self._move_owis_axis_locked(self._hardware_config["delay_line_axis"], position)
                    self._set_position_mm = api._clamp(position, api.STAGE_MIN_MM, api.STAGE_MAX_MM)
                elif "position_mm" in payload:
                    self._set_position_mm = api._clamp(float(payload["position_mm"]), api.STAGE_MIN_MM, api.STAGE_MAX_MM)
                elif "delta_ps" in payload:
                    self._set_position_mm = api._clamp(
                        self._set_position_mm - float(payload["delta_ps"]) * api.MM_PER_PS,
                        api.STAGE_MIN_MM,
                        api.STAGE_MAX_MM,
                    )
                elif "delta_mm" in payload:
                    self._set_position_mm = api._clamp(
                        self._set_position_mm + float(payload["delta_mm"]),
                        api.STAGE_MIN_MM,
                        api.STAGE_MAX_MM,
                    )
                return self.state()

        def stop_stage(self):
            with self._lock:
                if self._tango_stop_event is not None:
                    self._request_tango_stop_locked()
                    return self.state()
                if self._run_writer is not None:
                    self._finalize_run_locked("stopped")
                self._running = False
                self._real_time = False
                self._andor_order = None
                self._sync_locked()
                if self._control_mode_locked() == "tango":
                    self._stop_owis_axis_locked(self._hardware_config["delay_line_axis"])
                self._set_position_mm = self._position_mm
                return self.state()

        def move_sample_stage(self, payload):
            with self._lock:
                if self._tango_stop_event is not None:
                    raise RuntimeError("Wait for the Tango RAW run and device cleanup before manual sample motion")
                self._sync_sample_stage_locked()
                position = api._clamp(float(payload.get("position_mm", self._sample_set_position_mm)), 0.0, 150.0)
                if self._control_mode_locked() == "tango":
                    self._move_owis_axis_locked(self._hardware_config["sample_stage_axis"], position)
                self._sample_set_position_mm = position
                return self.state()

        def stop_sample_stage(self):
            with self._lock:
                if (self._tango_stop_event is not None
                        and self._hardware_config["sample_stage_axis"] == self._hardware_config["delay_line_axis"]):
                    self._request_tango_stop_locked()
                    return self.state()
                self._sync_sample_stage_locked()
                if self._control_mode_locked() == "tango":
                    self._stop_owis_axis_locked(self._hardware_config["sample_stage_axis"])
                self._sample_set_position_mm = self._sample_position_mm
                return self.state()


        def _tango_motion_target_locked(self):
            return (self._hardware_config["owis_aggregator_device"],
                    int(self._hardware_config["delay_line_axis"]),
                    int(self._hardware_config["sample_stage_axis"]))

        def _read_tango_motion(self, target):
            device, delay_axis, sample_axis = target
            try:
                proxy = api._tango_proxy(device, timeout_ms=3000)
                positions = api._parse_tango_dict(proxy.read_attribute("positions").value)
                raw_states = proxy.read_attribute("states").value
                states = api._parse_tango_dict(re.sub(
                    r"\btango\._tango\.DevState\.([A-Z_]+)\b", r"'\1'", str(raw_states)
                )) if isinstance(raw_states, str) else api._parse_tango_dict(raw_states)
                delay_pos = positions.get(delay_axis, positions.get(str(delay_axis)))
                sample_pos = positions.get(sample_axis, positions.get(str(sample_axis)))
                delay_state = states.get(delay_axis, states.get(str(delay_axis)))
                sample_state = states.get(sample_axis, states.get(str(sample_axis)))
                motion = {
                    "delay_line_axis": delay_axis,
                    "delay_line_state": str(delay_state),
                    "sample_stage_axis": sample_axis,
                    "sample_stage_state": str(sample_state),
                    "sample_stage_readback_valid": sample_pos is not None and api.math.isfinite(float(sample_pos)),
                }
                return (float(delay_pos) if delay_pos is not None else None,
                        float(sample_pos) if sample_pos is not None else None, motion, "")
            except Exception as exc:
                return None, None, None, str(exc)

        def _apply_tango_motion_locked(self, state, sample):
            delay_pos, sample_pos, motion, error = sample
            state["hardware_error"] = error
            if motion is not None:
                if delay_pos is not None:
                    self._position_mm = delay_pos
                if sample_pos is not None:
                    self._sample_position_mm = sample_pos
                state.update(
                    position_mm=round(self._position_mm, 5),
                    sample_position_mm=round(self._sample_position_mm, 5),
                    stage_moving=abs(self._set_position_mm - self._position_mm) > 0.0005,
                    sample_stage_moving=abs(self._sample_set_position_mm - self._sample_position_mm) > 0.0005,
                    tango_motion=motion,
                )
            return state

        def _read_tango_motion_state_locked(self, state):
            return self._apply_tango_motion_locked(state, self._read_tango_motion(self._tango_motion_target_locked()))

        def _refresh_live_tango_motion(self, target):
            sample = self._read_tango_motion(target)
            with self._lock:
                self._live_motion_snapshot = (target, api.time.monotonic(), sample)
                self._live_motion_refresh = None

        def _live_tango_motion_state_locked(self, state):
            target = self._tango_motion_target_locked()
            snapshot = self._live_motion_snapshot
            age = api.time.monotonic() - snapshot[1] if snapshot and snapshot[0] == target else float("inf")
            if self._live_motion_refresh is None and age >= 1.0:
                self._live_motion_refresh = api.threading.Thread(
                    target=self._refresh_live_tango_motion, args=(target,), daemon=True,
                    name="v0-live-owis-readback",
                )
                self._live_motion_refresh.start()
            if age < 3.0:
                return self._apply_tango_motion_locked(state, snapshot[2])
            return state

        def move_crystal(self):
            with self._lock:
                self._sync_locked()
                self._crystal_position = (self._crystal_position + 1) % 8
                return self.state()

        def reset(self):
            with self._lock:
                if self._tango_stop_event is not None:
                    self._tango_reset_requested = True
                    self._request_tango_stop_locked("aborted")
                    return self.state()
                if self._run_writer is not None:
                    self._finalize_run_locked("aborted", "Reset requested")
                self._reset_locked()
                self._run_status = "idle"
                self._run_error = ""
                self._resume_source = None
                self._scan_plan = None
                return self.state()

        def quality_cycle(self, identifier):
            with self._lock:
                if not self._real_time or self._running or self._control_mode_locked() != "tango":
                    return None
                return next((cycle for cycle in reversed(self._quality_cycles)
                             if cycle["id"] == identifier), None)

        def state(self, advance_active=False):
            with self._lock:
                tango_mode = self._control_mode_locked() == "tango"
                if not tango_mode:
                    self._sync_locked()
                    self._sync_sample_stage_locked()
                elif advance_active and (self._running or self._real_time):
                    self._sync_locked()
                state = {
                    "reference_quality_filter_supported": True,
                    "live_quality_archive_supported": True,
                    "live_quality_cycle": (
                        self._quality_cycles[-1]["id"]
                        if tango_mode and self._real_time and not self._running
                        and not self._andor_error and self._last_spectra.get("background_available")
                        and self._quality_cycles
                        and self._quality_cycles[-1]["frame"] == self._spectrometer_frames
                        else None
                    ),
                    "accelerator_hz": api.ACCELERATOR_HZ,
                    "spectrometer_hz": api.SPECTROMETER_HZ,
                    "spectrometer_burst": api.SPECTROMETER_BURST,
                    "stage_speed_mm_per_sec": api.STAGE_SPEED_MM_PER_SEC,
                    "running": self._running,
                    "real_time": self._real_time,
                    "faraday_closed": self._faraday_closed,
                    "electron_state": "OFF" if self._faraday_closed else "ON",
                    "current_index": self._current_index,
                    "pulses_at_point": self._pulses_at_point,
                    "total_pulses": self._total_pulses,
                    "spectrometer_frames": self._spectrometer_frames,
                    "andor_error": self._andor_error,
                    # The dashboard counter is passive and does not probe DAQ.
                    "daq_counter": {
                        "value": None,
                        "rate_hz": 0.0,
                        "active": False,
                        "error": "not probed",
                    },
                    "position_mm": round(self._position_mm, 5),
                    "set_position_mm": round(self._set_position_mm, 5),
                    "stage_moving": abs(self._set_position_mm - self._position_mm) > 0.0005,
                    "crystal_position": self._crystal_position,
                    "control_mode": self._control_mode_locked(),
                    "hardware_config": dict(self._hardware_config),
                    "sample_position_mm": round(self._sample_position_mm, 5),
                    "sample_set_position_mm": round(self._sample_set_position_mm, 5),
                    "sample_stage_moving": abs(self._sample_set_position_mm - self._sample_position_mm) > 0.0005,
                    "settings": dict(self._settings),
                    "run": {
                        "id": self._run_writer.run_id if self._run_writer is not None else self._run_artifacts.get("run_id"),
                        "status": self._run_status,
                        "error": self._run_error,
                        "sample_name": self._run_sample_name,
                        "output_dir": self._run_output_dir,
                        "artifacts": dict(self._run_artifacts),
                        "raw_groups": list(self._run_raw_groups),
                        "acquisition_contract": "andor-v0-raw-order-v1" if self._tango_run_plan is not None and tango_mode else "andor-two-track-spectra-v1" if tango_mode else "v0-raw6-scan-v1",
                        "tango_run_plan_fingerprint": self._tango_run_plan.fingerprint if self._tango_run_plan is not None else None,
                        "tango_pending_order": self._tango_order_id,
                        "rejected_cycles": self._tango_rejected_cycles,
                        "quality_rejected_cycles": self._tango_quality_rejected_cycles,
                        "cleanup_errors": list(self._tango_cleanup_errors),
                        "scan_plan": self._scan_plan.to_dict() if self._scan_plan is not None else None,
                        "resume_available": self._resume_available_locked(),
                    },
                    "wavelengths": self._wavelengths,
                    "delays": self._delays,
                    "heatmap": self._heatmap,
                    "live_od": self._live_od,
                    "spectra": self._last_spectra,
                }
                # RAW orders advance only in the worker. Once cleanup has ended,
                # preserve the existing passive OWIS readback for manual controls.
                if not tango_mode or self._tango_stop_event is not None or not self._tango_done_event.is_set():
                    return state
                if advance_active and self._real_time:
                    # The slower OWIS bus must not stall CCD order consumption or the spectrum response.
                    return self._live_tango_motion_state_locked(state)
                return self._read_tango_motion_state_locked(state)

    api.PumpProbeV0Controller = PumpProbeV0Controller
