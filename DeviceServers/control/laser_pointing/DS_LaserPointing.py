import json
import hashlib
import os
import sys
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from math import hypot as hypot, isfinite
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic, sleep
from typing import Dict, Optional, Sequence, Tuple, Union
from uuid import uuid4
from collections import deque


import numpy as np
from tango import AttrWriteType, Database, DevState, DispLevel
from tango.server import attribute, command, device_property
from taurus import Device

app_folder = Path(__file__).resolve().parents[3]
sys.path.append(str(app_folder))

from DeviceServers.control.laser_pointing.beam_radial import RADIAL_CENTRE_VERSION
from DeviceServers.control.laser_pointing.alignment_journal import (
    AlignmentJournal, json_evidence, shadow_prediction,
)

try:
    from DeviceServers.base.control import DS_ControlPosition
except ModuleNotFoundError:
    from base.control import DS_ControlPosition

try:
    from DeviceServers.control.laser_pointing.automatic_search import (
        SearchParameters,
        bounded_pattern_search,
        optical_point_group,
    )
    from DeviceServers.control.laser_pointing.beam_metrics import (
        beam_contour_symmetry,
        camera_contour_profile,
    )
    from DeviceServers.control.laser_pointing.alignment_quality import (
        centering_verification, finite_nonnegative, median_aperture_delta,
    )
    from DeviceServers.control.laser_pointing.confirmed_search import (
        confirmed_centering_search, CenteringSearchCancelled,
    )
    from DeviceServers.control.laser_pointing.aperture_capture import find_capture_window
    from DeviceServers.control.laser_pointing.aperture_geometry import (
        aperture_image_residual, ApertureGeometryUnavailable,
    )
    from DeviceServers.control.laser_pointing.learned_response import (
        learned_response_search, ResponseParameters, InvalidBeamMeasurement, LearnedSearchCancelled,
        ApertureResidualUnidentified, symmetry_refinement_search, OpticalReturnUnconfirmed,
        verified_gaussian_clearance,
    )
except ModuleNotFoundError:
    from automatic_search import (
        SearchParameters,
        bounded_pattern_search,
        optical_point_group,
    )
    from beam_metrics import beam_contour_symmetry, camera_contour_profile
    from DeviceServers.control.laser_pointing.alignment_quality import centering_verification, finite_nonnegative, median_aperture_delta
    from DeviceServers.control.laser_pointing.confirmed_search import confirmed_centering_search, CenteringSearchCancelled
    from DeviceServers.control.laser_pointing.aperture_capture import find_capture_window
    from DeviceServers.control.laser_pointing.aperture_geometry import aperture_image_residual, ApertureGeometryUnavailable
    from DeviceServers.control.laser_pointing.learned_response import learned_response_search, ResponseParameters, InvalidBeamMeasurement, LearnedSearchCancelled, ApertureResidualUnidentified, verified_gaussian_clearance, symmetry_refinement_search, OpticalReturnUnconfirmed


SOURCE_ALIGNMENT_STEPS_PCT = (20.0, 9.0, 9.0, 9.0)
CAPTURE_SEARCH_MODES = ("capture_staged", "source_staged")


DEFAULT_SEARCH_CONFIG = {
    # Staged, explicit opt-in: existing deployed defaults remain unchanged.
    "alignment_objective": "roundness",
    # Explicit opt-in only. Physical response calibration has not been verified.
    "centering_strategy": "pattern",
    "centre_model": "gaussian_2d",
    "shape_metric": "none",
    "symmetry_minimum_improvement_pct": 0.0,
    "response_probe_step": 1.0,
    "response_maximum_condition": 50.0,
    "centering_tolerance_px": 1.0,
    "centering_minimum_improvement_px": 0.1,
    "measurement_repetitions": 3,
    "fast_alignment": False,
    "response_measurement_noise_px": 0.5,
    "confirmation_noise_multiplier": 2.0,
    "ellipticity_tolerance_pct": 7.0,
    "centering_check_aperture_pair": True,
    # Set once at search startup, then preserve through numbered point changes.
    # None retains the operator's current source-aperture setting.
    "source_aperture_role": "MainLaserDiaphragm1",
    "source_aperture_target_pct": None,
    "mode": "sensitive",
    "initial_step": 10.0,
    "minimum_step": 2.0,
    "step_schedule": [10.0, 6.0, 2.0],
    "radius": 30.0,
    "tolerance_px": 2.0,
    "roundness_tolerance_pct": 7.0,
    "minimum_improvement_px": 0.1,
    "unchanged_response_tolerance_px": 0.25,
    "probe_repetitions": 3,
    "max_evaluations": 16,
    "max_cycles": 2,
    "samples": 3,
    "invalid_frame_retries": 5,
    "sample_interval_s": 0.2,
    "camera_frame_wait_s": 0.25,
    "motion_timeout_s": 180.0,
    "motion_poll_s": 0.2,
    "position_tolerance": 0.05,
    "position_stable_reads": 2,
    "groups": [],
    "point_pairs": {},
    "camera_verified_roles": [],
    "restore_point": "",
    "adaptive_learning": True,
    "adaptive_min_step": 0.125,
    "adaptive_backoff": 0.5,
    "adaptive_growth": 1.15,
    "point_step_limits": {},
    "point_probe_repetitions": {},
    "aperture_sweep_enabled": True,
    "aperture_sweep_positions": 4,
    "aperture_cycle_count": 2,
    "aperture_samples": 1,
    "aperture_drift_weight": 0.5,
    "group_plateau_probe_limit": 5,
    "group_plateau_min_improvement_pct": 5.0,
    "stagnation_pass_limit": 5,
    "stagnation_min_improvement_pct": 5.0,
}


class SearchCancelled(RuntimeError):
    """Raised internally when cancellation occurs during a measurement."""


class AxisStopUnconfirmed(RuntimeError):
    """An OWIS stop failed or the stage did not settle."""


class LaserNotVisible(RuntimeError):
    """Raised when Basler has no valid laser centroid."""


class DS_LaserPointing(DS_ControlPosition):
    """Alternate optical planes and minimise their beam-contour asymmetry."""

    RULES = {
        "start_cgc": [DevState.ON],
        "stop_cgc": [DevState.ON],
        "start_automatic_search": [DevState.ON],
        "pause_automatic_search": [DevState.ON],
        "resume_automatic_search": [DevState.ON],
        "stop_automatic_search": [DevState.ON],
        "cancel_automatic_search": [DevState.ON],
        "accept_alignment_reference": [DevState.ON],
        "save_current_alignment_reference": [DevState.ON],
        "apply_controller_point": [DevState.ON],
        "update_controller_point": [DevState.ON],
        "select_manual_point": [DevState.ON],
        "initialize_active_pair": [DevState.ON],
        "move_active_actuator": [DevState.ON],
        **DS_ControlPosition.RULES,
    }
    _version_ = "0.2"
    _model_ = "LaserPointing Controller"
    polling = 500

    automatic_search_defaults = device_property(
        dtype=str, default_value=json.dumps(DEFAULT_SEARCH_CONFIG)
    )
    alignment_reference_property = device_property(dtype=str, default_value="{}")
    alignment_reference_history_property = device_property(dtype=(str,), default_value=[])
    alignment_pending_reference_property = device_property(dtype=str, default_value="{}")
    alignment_session_events_property = device_property(dtype=(str,), default_value=[])
    adaptive_search_model_property = device_property(dtype=str, default_value="{}")
    alignment_journal_file = device_property(dtype=str, default_value="",
        doc="Alignment evidence SQLite path. Defaults to a controller-specific database under LOGS/laser-pointing.")
    full_open_endpoint_calibrations = device_property(dtype=str, default_value="{}",
        doc="Explicit diaphragm full-open endpoint/counter definitions; no motor motion is used for counter calibration.")

    @command(dtype_in=str, dtype_out=str)
    def calibrate_full_open_endpoint(self, role):
        """Define a configured iris counter at its already-confirmed endpoint."""
        if self._search_is_running() or self._point_application_is_running():
            raise RuntimeError('Wait for the active optical operation to finish')
        device = self._device_for_role(str(role))
        if not self._calibrate_full_open_endpoint(device, 100., self._search_config):
            raise RuntimeError('Configured full-open endpoint is not confirmed; no movement was commanded')
        actual, state = self._fresh_position_and_state(device)
        return json.dumps(dict(role=str(role), position=actual, state=state,
                               endpoint=self._fresh_endpoint_state(device), physical_motion_commanded=False))

    def init_device(self):
        old_stop = getattr(self, "_search_stop", None)
        if old_stop is not None:
            self._restore_on_cancel = False
            old_stop.set()
        old_pause = getattr(self, "_search_pause", None)
        if old_pause is not None:
            old_pause.clear()

        self.sample_time = 1
        self.cgc = False
        self.deltas = [0.0, 0.0]
        self.current_pos = {"X": 0.0, "Y": 0.0}
        self.previos_pos = {"X": 0.0, "Y": 0.0}
        self.positions_before_pid = {}
        self._search_lock = Lock()
        self._alignment_event_lock = Lock()
        self._search_stop = Event()
        self._search_pause = Event()
        self._search_thread: Optional[Thread] = None
        self._point_application_thread: Optional[Thread] = None
        self._manual_motion_active = False
        self._unconfirmed_axis_stop = None
        self._search_status = "idle"
        self._search_progress: Dict = {}
        self._search_history = []
        self._search_started_at = None
        self._search_session_id = ""
        self._search_initial_state = {}
        self._restore_on_cancel = False
        self._pause_active = False
        self._progress_before_pause = {}
        self._last_beam_shape = None
        self._active_point = ""
        self._actuator_initialization_status = {
            "phase": "idle",
            "group": 0,
            "message": "Start automatic search prepares its optical sequence and mounts",
        }

        super().init_device()
        # Numbered points retain their camera-routing flipper states. Working
        # is different: it is the open-beam operating state, so every
        # configured diaphragm is open and every configured shutter is down.
        self._normalise_working_rule()
        camera_name = self.ds_dict["Camera"]
        self.devices[camera_name] = Device(camera_name)
        self._search_config = self._normalise_search_config(
            self.automatic_search_defaults
        )
        self._alignment_reference = self._json_object(
            self.alignment_reference_property
        )
        self._alignment_pending_reference = self._json_object(
            self.alignment_pending_reference_property
        )
        self._alignment_reference_history = self._string_list(
            self.alignment_reference_history_property
        )
        self._alignment_session_events = self._string_list(
            self.alignment_session_events_property
        )
        self._adaptive_search_model = self._json_object(
            self.adaptive_search_model_property
        )
        journal_name = self.get_name().replace('/', '_').lower() + '.sqlite3'
        self._alignment_journal = AlignmentJournal(Path(self.alignment_journal_file)
            if self.alignment_journal_file else app_folder / 'LOGS' / 'laser-pointing' / journal_name)
        self._alignment_journal_error = ''
        self._alignment_event_count = len(self._alignment_session_events)
        self._alignment_event_json = (
            self._alignment_session_events[-1]
            if self._alignment_session_events else "{}"
        )
        self._configure_alignment_events()
        self.register_variables_for_archive()
        self.turn_on()
        self._write_alignment_journal('controller_started', session_id=uuid4().hex,
            process_id=os.getpid())

    def register_variables_for_archive(self):
        super().register_variables_for_archive()

    def find_device(self):
        argreturn = self.server_id, self.device_id
        self._device_id_internal, self._uri = argreturn

    def get_controller_status_local(self) -> Union[int, str]:
        return super().get_controller_status_local()

    def turn_on_local(self) -> Union[int, str]:
        self.set_state(DevState.ON)
        return 0

    def turn_off_local(self) -> Union[int, str]:
        self._restore_on_cancel = False
        self._search_stop.set()
        self.set_state(DevState.OFF)
        return 0

    @attribute(label="Alignment operating mode", dtype=str, access=AttrWriteType.READ)
    def alignment_mode(self):
        """Report which workflow owns the controller, independently of client tabs."""
        if self._search_is_running() or self._alignment_acceptance_is_pending():
            return "automatic"
        if (getattr(self, "_manual_motion_active", False)
                or self._point_application_is_running()):
            return "manual"
        return "idle"

    @attribute(
        label="Automatic search status",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def automatic_search_status(self):
        return self._search_status

    @attribute(label="Automatic startup preparation version", dtype=int, access=AttrWriteType.READ)
    def automatic_preparation_version(self):
        return 2

    @attribute(label="DM staged alignment supported", dtype=bool, access=AttrWriteType.READ)
    def source_staged_alignment_supported(self):
        return not any(str(role).lower().startswith("translationstage") for role in self.ds_dict)

    @attribute(label="Elliptical intensity symmetry supported", dtype=bool, access=AttrWriteType.READ)
    def elliptical_symmetry_alignment_supported(self):
        if not self._elliptical_symmetry_layout_supported():
            return False
        try:
            from DeviceServers.control.laser_pointing.beam_elliptical_symmetry import elliptical_intensity_symmetry
            return callable(elliptical_intensity_symmetry)
        except ImportError:
            return False

    def _elliptical_symmetry_layout_supported(self):
        devices = getattr(self,'ds_dict',{}) or {}
        return (not any(str(role).lower().startswith('translationstage') for role in devices)
                and 'cam2' not in str(devices.get('Camera','')).lower())

    def _validate_shape_alignment_layout(self, config):
        if config.get('shape_metric') == 'elliptical_intensity' and not self._elliptical_symmetry_layout_supported():
            raise ValueError('elliptical_intensity alignment is unsupported for Cam2/translation layouts; routing is not validated')

    @attribute(label="Aperture capture trace", dtype=str, access=AttrWriteType.READ)
    def automatic_aperture_capture(self):
        return json.dumps(getattr(self, "_aperture_capture_trace", {}), sort_keys=True)

    @attribute(
        label="Automatic search progress",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def automatic_search_progress(self):
        progress = dict(self._search_progress)
        if source_stages := getattr(self, "_source_alignment_stages", None):
            progress["source_stages"] = source_stages
        return json.dumps(progress, sort_keys=True)

    @attribute(
        label="Automatic search convergence history",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def automatic_search_history(self):
        """Chronological beam-roundness observations for time-based plots."""

        return json.dumps(list(self._search_history), sort_keys=True)

    @attribute(
        label="Last alignment session event",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def alignment_session_event_json(self):
        return self._alignment_event_json

    @attribute(
        label="Alignment session event count",
        dtype=int,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def alignment_session_event_count(self):
        return int(self._alignment_event_count)

    @attribute(
        label="Accepted alignment reference",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def alignment_reference_json(self):
        return json.dumps(self._alignment_reference, sort_keys=True)

    @attribute(
        label="Accepted alignment reference revision",
        dtype=int,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def alignment_reference_revision(self):
        return len(self._alignment_reference_history)

    @attribute(
        label="Alignment awaiting operator acceptance",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def alignment_pending_reference_json(self):
        return json.dumps(self._alignment_pending_reference, sort_keys=True)

    @attribute(
        label="Active optical point",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def active_point(self):
        return self._active_point

    @attribute(
        label="Active actuator group",
        dtype=int,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def active_actuator_group(self):
        return optical_point_group(self._active_point)

    @attribute(
        label="Active actuator initialisation status",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def actuator_initialization_status(self):
        return json.dumps(self._actuator_initialization_status, sort_keys=True)

    @attribute(
        label="Automatic search configuration",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ_WRITE,
    )
    def automatic_search_config(self):
        return json.dumps(self._search_config, sort_keys=True)

    def write_automatic_search_config(self, value):
        if self._search_is_running():
            raise RuntimeError("automatic search configuration is locked while running")
        config = self._normalise_search_config(value)
        self._validate_shape_alignment_layout(config)
        self._search_config = config

    @attribute(
        label="Learned automatic-search response model",
        dtype=str,
        display_level=DispLevel.OPERATOR,
        access=AttrWriteType.READ,
    )
    def adaptive_search_model_json(self):
        return json.dumps(
            getattr(self, "_adaptive_search_model", {}), sort_keys=True
        )

    @command(
        dtype_in=str,
        dtype_out=int,
        doc_in="Optional JSON object overriding automatic-search configuration.",
    )
    def start_automatic_search(self, configuration=""):
        """Start a serialized worker and return immediately."""
        with self._search_lock:
            self._require_confirmed_axis_stop()
            if self._search_is_running():
                return -1
            if self._alignment_pending_reference:
                raise RuntimeError(
                    "accept the completed alignment or cancel and restore it "
                    "before starting another search"
                )
            if self._point_application_is_running():
                raise RuntimeError(
                    "cannot start automatic search while applying an optical point"
                )
            try:
                config = dict(self._search_config)
                if str(configuration).strip():
                    override = json.loads(str(configuration))
                    if not isinstance(override, dict):
                        raise ValueError("search command input must be a JSON object")
                    config.update(override)
                config = self._normalise_search_config(config)
                self._validate_shape_alignment_layout(config)
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                self._search_status = f"error: {error}"
                self.error(self._search_status)
                return -1

            self._search_stop.clear()
            self._search_pause.clear()
            self.cgc = True
            self._search_status = "running"
            self._search_history = []
            self._source_alignment_stages = []
            self._search_started_at = monotonic()
            self._search_session_id = str(uuid4())
            self._search_initial_state = {}
            self._restore_on_cancel = True
            self._pause_active = False
            self._progress_before_pause = {}
            self._search_progress = {
                "phase": "starting",
                "config": config,
                "session_id": self._search_session_id,
                "accepted_reference_revision": len(
                    self._alignment_reference_history
                ),
            }
            self._search_thread = Thread(
                target=self._automatic_search_worker,
                args=(config,),
                name=f"{self.device_name}-automatic-search",
                daemon=True,
            )
            self._record_alignment_event("search_start_requested")
            self._search_thread.start()
        return 0

    @command(dtype_out=int)
    def pause_automatic_search(self):
        """Pause at the next safe checkpoint without losing search state."""

        if not self._search_is_running() or self._search_status != "running":
            return -1
        if self._search_pause.is_set():
            return 0
        self._search_pause.set()
        self._search_status = "pausing"
        self._record_alignment_event("pause_requested")
        return 0

    @command(dtype_out=int)
    def resume_automatic_search(self):
        """Continue the same worker, objective state, and convergence history."""

        if (
            not self._search_is_running()
            or self._search_status not in ("pausing", "paused")
            or not self._search_pause.is_set()
        ):
            return -1
        self._search_pause.clear()
        self._search_status = "running"
        self._record_alignment_event("resume_requested")
        return 0

    @command(dtype_out=int)
    def stop_automatic_search(self):
        """Cancel the search and asynchronously restore its captured baseline."""

        self._require_confirmed_axis_stop()
        if self._search_status in ("cancelling", "restoring", "cancelling; keeping current"):
            return -1
        self._restore_on_cancel = True
        if self._alignment_pending_reference:
            candidate = dict(self._alignment_pending_reference)
            baseline = candidate.get("initial_state") or self._search_initial_state
            restore_config = dict(
                candidate.get("search_config") or self._search_config
            )
            self._search_session_id = str(candidate.get("session_id", ""))
            self._search_stop.clear()
            self._search_pause.clear()
            self._search_status = "restoring"
            self._search_thread = Thread(
                target=self._restore_completed_alignment_worker,
                args=(baseline, restore_config),
                name=f"{self.device_name}-restore-alignment",
                daemon=True,
            )
            self._record_alignment_event("completed_alignment_rejected")
            self._search_thread.start()
            return 0
        self._search_stop.set()
        self._search_pause.clear()
        self.cgc = False
        if self._search_is_running():
            self._search_status = "cancelling"
            self._record_alignment_event("cancel_and_restore_requested")
        return 0

    @command(dtype_out=int)
    def cancel_automatic_search(self):
        """Stop the current search or point application at its current position."""

        if self._search_status in (
            "cancelling",
            "restoring",
            "cancelling; keeping current",
        ):
            return -1
        if getattr(self, "_unconfirmed_axis_stop", None):
            if self._search_is_running() or self._point_application_is_running():
                return -1
            self._search_status = "cancelling; keeping current"
            self._search_progress = {
                **self._search_progress,
                "phase": "cancelling_keep_current",
                "message": "Retrying the OWIS stop and checking position readback",
            }
            self._point_application_thread = Thread(
                target=self._retry_axis_stop, name=f"{self.device_name}-stop-axis", daemon=True,
            )
            self._point_application_thread.start()
            return 0

        self._restore_on_cancel = False
        if self._alignment_pending_reference:
            retained_point = str(
                self._alignment_pending_reference.get("active_point", "")
            )
            self._clear_pending_reference()
            if retained_point in self.controller_rules:
                self._active_point = retained_point
                self._actuator_initialization_status = {
                    "phase": "manual_point_selected",
                    "group": optical_point_group(retained_point),
                    "point": retained_point,
                    "message": (
                        f"Kept {retained_point} after cancelling without restore"
                    ),
                }
            self._search_status = "cancelled; current alignment kept"
            self._search_progress = {
                **self._search_progress,
                "phase": "cancelled_keep_current",
                "session_id": self._search_session_id,
                "message": (
                    "Stopped without restoring; current alignment is kept"
                ),
            }
            self._record_alignment_event(
                "completed_alignment_kept_without_reference"
            )
            return 0
        if not (self._search_is_running() or self._point_application_is_running()):
            return -1
        self.cgc = False
        self._search_status = "cancelling; keeping current"
        self._search_progress = {
            **self._search_progress,
            "phase": "cancelling_keep_current",
            "message": "Stopping the current optical operation",
        }
        self._search_stop.set()
        self._search_pause.clear()
        if self._search_is_running():
            self._record_alignment_event("cancel_keep_current_requested")
        else:
            self._record_alignment_event(
                "point_cancel_requested", source="manual", session_id=str(uuid4()),
                point=self._search_progress.get("point", ""),
            )
        return 0

    @command(
        dtype_in=str,
        dtype_out=int,
        doc_in="Optional JSON metadata, for example an operator comment.",
    )
    def accept_alignment_reference(self, metadata=""):
        """Persist the completed state as a new, revisioned reference."""

        if self._search_is_running():
            raise RuntimeError("wait for automatic alignment to finish")
        details = {}
        if str(metadata).strip():
            details = json.loads(str(metadata))
            if not isinstance(details, dict):
                raise ValueError("acceptance metadata must be a JSON object")
        return self._accept_pending_alignment_reference(details)

    @command(
        dtype_in=str,
        dtype_out=int,
        doc_in="Optional JSON metadata for a manually aligned reference.",
    )
    def save_current_alignment_reference(self, metadata=""):
        """Save the current manual alignment without requiring an auto run."""

        if self._search_is_running():
            raise RuntimeError("wait for automatic alignment to finish")
        if self._point_application_is_running():
            raise RuntimeError("wait for the optical point to finish applying")
        if self._alignment_pending_reference:
            raise RuntimeError(
                "accept or cancel the pending automatic result first"
            )
        details = {}
        if str(metadata).strip():
            details = json.loads(str(metadata))
            if not isinstance(details, dict):
                raise ValueError("reference metadata must be a JSON object")
        self._search_session_id = str(uuid4())
        candidate = self._capture_alignment_state()
        candidate.update({
            "session_id": self._search_session_id,
            "completed_at_utc": self._utc_now(),
            "source": "manual",
            "manual_reference": True,
            "converged": None,
            "verification": [],
            "search_config": dict(self._search_config),
        })
        self._search_progress = {
            "phase": "saving_manual_reference",
            "session_id": self._search_session_id,
            "message": "Saving current manual alignment as next-day reference",
        }
        return self._persist_alignment_reference(candidate, {
            **details,
            "manual": True,
        })

    def _accept_pending_alignment_reference(self, details=None):
        """Persist a verified candidate, including from the completing worker."""

        candidate = dict(self._alignment_pending_reference)
        if not candidate:
            raise RuntimeError("there is no completed alignment awaiting acceptance")
        current_state = self._capture_alignment_state()
        mismatches = self._alignment_state_mismatches(candidate, current_state)
        if mismatches:
            raise RuntimeError(
                "alignment hardware changed after the search finished; "
                "discard and restore or run the alignment again: "
                + "; ".join(mismatches)
            )
        return self._persist_alignment_reference(candidate, details)

    def _persist_alignment_reference(self, candidate: Dict, details=None):
        """Append one already-captured alignment to durable reference history."""

        details = dict(details or {})
        reference = {
            **candidate,
            "source": "manual" if candidate.get("manual_reference") else "automatic",
            "accepted_at_utc": self._utc_now(),
            "acceptance": details,
            "revision": len(self._alignment_reference_history) + 1,
        }
        encoded = json.dumps(reference, separators=(",", ":"), sort_keys=True)
        history = [*self._alignment_reference_history, encoded]
        self._persist_alignment_properties({
            "alignment_reference_property": encoded,
            "alignment_reference_history_property": history,
            "alignment_pending_reference_property": "{}",
        })
        self._alignment_reference = reference
        self._alignment_reference_history = history
        self._alignment_pending_reference = {}
        self._search_status = "reference accepted"
        self._search_progress = {
            **self._search_progress,
            "acceptance_required": False,
            "accepted_reference_revision": reference["revision"],
            "accepted_at_utc": reference["accepted_at_utc"],
        }
        self._record_alignment_event(
            "reference_accepted", source=reference["source"],
            session_id=reference["session_id"], revision=reference["revision"]
        )
        self._push_alignment_value(
            "alignment_reference_json", encoded
        )
        self._push_alignment_value(
            "alignment_reference_revision", reference["revision"]
        )
        self._push_alignment_value("alignment_pending_reference_json", "{}")
        return reference["revision"]

    @command(dtype_in=str, dtype_out=str)
    def update_controller_point(self, request_json):
        """Persist aperture targets without moving optics or changing routing."""
        request = json.loads(request_json)
        if not isinstance(request, dict):
            raise ValueError("point update must be a JSON object")
        point = request.get("point")
        settings = request.get("settings")
        expected = request.get("expected_settings")
        if not isinstance(settings, dict) or not settings:
            raise ValueError("provide aperture settings to update")
        with self._search_lock:
            if (self._search_is_running() or self._point_application_is_running()
                    or getattr(self, "cgc", False)):
                raise RuntimeError("cannot edit a point while alignment or an optical move is running")
            if getattr(self, "_alignment_pending_reference", {}):
                raise RuntimeError("accept or reject the pending alignment before editing a point")
            if point not in self.controller_rules or optical_point_group(point) == 0:
                raise ValueError("only numbered optical points can be edited")
            current = self.controller_rules[point]
            # The browser receives tuples as JSON arrays. Compare the same
            # representation to avoid either false conflicts or lost edits.
            if expected != json.loads(json.dumps(current)):
                raise RuntimeError("point settings changed; reopen the editor before saving")
            updated = dict(current)
            for role, value in settings.items():
                if (role not in current or role not in self.ds_dict
                        or not ("diaphragm" in role.lower() or "halfwave" in role.lower())):
                    raise ValueError(f"{role} is not an editable aperture target")
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{role} must be a number between 0 and 100")
                if not isfinite(value) or not 0 <= value <= 100:
                    raise ValueError(f"{role} must be between 0 and 100")
                updated[role] = float(value)
            rules = self.controller_rules.copy()
            rules[point] = updated
            # Database failure leaves the previous runtime rule intact.
            self._persist_alignment_properties({"controller_rules": repr(rules)})
            self.controller_rules = rules
            if self._active_point == point:
                self._active_point = ""
                self._actuator_initialization_status = {
                    "phase": "preset_updated", "group": 0,
                    "message": f"{point} saved; apply the point to confirm the new targets",
                }
            self._record_alignment_event("point_preset_updated", source="manual",
                                         session_id=str(uuid4()), point=point,
                                         before=current, after=updated)
            return json.dumps({"point": point, "settings": updated})

    @command(
        dtype_in=str,
        dtype_out=int,
        doc_in="Controller point name, for example point3 or working.",
    )
    def apply_controller_point(self, point_name):
        """Start applying one complete optical preset through the controller.

        This is the browser-safe equivalent of clicking a point in the Qt
        composite widget: the controller owns all child-device coordination
        and publishes the point only after actual motor readback.  The Tango
        command returns immediately so long optical movements do not occupy
        the device serialization monitor and time out browser clients.
        """
        point_name = str(point_name).strip()
        if point_name not in self.controller_rules:
            raise ValueError(f"unknown controller point: {point_name}")

        with self._search_lock:
            self._require_confirmed_axis_stop()
            if self._search_is_running():
                raise RuntimeError("cannot apply a point while automatic search is running")
            if self._alignment_acceptance_is_pending():
                raise RuntimeError(
                    "accept the completed alignment or cancel and restore it first"
                )
            if self._point_application_is_running():
                raise RuntimeError("another optical point is already being applied")
            self._search_stop.clear()
            # A partially applied preset must not leave either mount pair
            # unlocked under the previously selected point.
            self._active_point = ""
            self._actuator_initialization_status = {
                "phase": "point_applying",
                "group": 0,
                "message": f"Applying {point_name}; alignment mounts are locked",
            }
            self._search_progress = {
                "phase": "manual_point",
                "point": point_name,
                "message": f"Applying {point_name}",
            }
            self._point_application_thread = Thread(
                target=self._point_application_worker,
                args=(point_name, dict(self._search_config)),
                name=f"{self.device_name}-apply-{point_name}",
                daemon=True,
            )
            self._point_application_thread.start()
        return 0

    @command(
        dtype_in=str,
        dtype_out=int,
        doc_in="Point name used only to select the active manual Standa pair.",
    )
    def select_manual_point(self, point_name):
        """Select a manual mount pair without moving any laser-path hardware."""

        point_name = str(point_name).strip()
        if point_name not in self.controller_rules:
            raise ValueError(f"unknown controller point: {point_name}")
        if optical_point_group(point_name) == 0:
            raise ValueError("manual Standa control requires a numbered optical point")

        with self._search_lock:
            self._require_confirmed_axis_stop()
            if self._search_is_running():
                raise RuntimeError(
                    "cannot select a manual point while automatic search is running"
                )
            if self._alignment_acceptance_is_pending():
                raise RuntimeError(
                    "accept the completed alignment or cancel and restore it first"
                )
            if self._point_application_is_running():
                raise RuntimeError(
                    "cannot select a manual point while an optical preset is applying"
                )
            self._publish_active_point(point_name)
            self._search_progress = {
                "phase": "manual_point_selected",
                "point": point_name,
                "message": (
                    f"Selected {point_name} for manual Standa control; "
                    "laser-path hardware was not moved"
                ),
            }
        return 0

    def _point_application_worker(self, point_name: str, config: Dict):
        try:
            self._apply_point(point_name, {**config, '_manual_point_application': True})
        except AxisStopUnconfirmed as error:
            self._publish_axis_stop_error(error)
        except SearchCancelled:
            self._search_status = "cancelled; current alignment kept"
            self._search_progress = {
                "phase": "manual_point_cancelled",
                "point": point_name,
                "message": f"Applying {point_name} was cancelled",
            }
            self._actuator_initialization_status = {
                "phase": "point_application_cancelled",
                "group": 0,
                "message": f"Applying {point_name} was cancelled; mounts remain locked",
            }
        except Exception as error:
            if self._search_stop.is_set():
                self._search_status = "point application failed"
            self._search_progress = {
                "phase": "manual_point_error",
                "point": point_name,
                "message": f"Could not apply {point_name}: {error}",
            }
            self._actuator_initialization_status = {
                "phase": "point_application_error",
                "group": 0,
                "message": f"Could not apply {point_name}; mounts remain locked",
            }
            self.error(self._search_progress["message"])
        else:
            self._search_progress = {
                "phase": "manual_point_complete",
                "point": point_name,
                "message": f"Applied {point_name}",
            }

    @command(dtype_out=int)
    def initialize_active_pair(self):
        """Initialise the selected X/Y pair in deterministic sequence.

        Point selection is the safety interlock. The command never selects a
        point and never initialises axes from the inactive pair.
        """

        with self._search_lock:
            if self._search_is_running():
                raise RuntimeError(
                    "cannot initialise alignment mounts during automatic search"
                )
            if self._alignment_acceptance_is_pending():
                raise RuntimeError(
                    "accept the completed alignment or cancel and restore it first"
                )
            if self._point_application_is_running():
                raise RuntimeError(
                    "cannot initialise alignment mounts while applying an optical point"
                )
            group_index = optical_point_group(self._active_point)
            if group_index == 0:
                raise RuntimeError(
                    "select optical point 1-3 or 4-6 before initialising a Standa pair"
                )
            group_name, roles = self._actuator_group_entry(group_index)
            completed = []
            self._actuator_initialization_status = {
                "phase": "starting",
                "group": group_index,
                "group_name": group_name,
                "roles": list(roles),
                "completed": [],
                "message": f"Initialising Standa pair {group_index}",
            }
            try:
                for axis_index, role in enumerate(roles, start=1):
                    device = self._device_for_role(role)
                    self._actuator_initialization_status = {
                        "phase": "initializing_axis",
                        "group": group_index,
                        "group_name": group_name,
                        "role": role,
                        "axis_index": axis_index,
                        "axis_count": len(roles),
                        "completed": list(completed),
                        "message": (
                            f"Initialising {role} ({axis_index}/{len(roles)})"
                        ),
                    }
                    device.turn_on()
                    lifecycle = self._actuator_lifecycle(device)
                    if not lifecycle["ready"]:
                        detail = lifecycle["detail"] or lifecycle["state"]
                        raise RuntimeError(f"{role} did not initialise: {detail}")
                    completed.append(role)
            except Exception as error:
                self._actuator_initialization_status = {
                    "phase": "failed",
                    "group": group_index,
                    "group_name": group_name,
                    "completed": list(completed),
                    "message": str(error),
                }
                raise

            self._actuator_initialization_status = {
                "phase": "complete",
                "group": group_index,
                "group_name": group_name,
                "roles": list(roles),
                "completed": list(completed),
                "message": f"Standa pair {group_index} is initialised",
            }
        return 0

    @command(
        dtype_in=str,
        dtype_out=int,
        doc_in='JSON object with an actuator "role" and absolute "target".',
    )
    def move_active_actuator(self, request):
        """Move one mount axis only when its optical point owns the pair.

        This is the authoritative interlock used by the web client.  A manual
        move is refused until a numbered point has been applied successfully,
        and roles from the inactive X/Y pair are never accepted.
        """

        try:
            payload = json.loads(str(request))
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError("actuator move must be a JSON object") from error
        if not isinstance(payload, dict):
            raise ValueError("actuator move must be a JSON object")
        role = str(payload.get("role", "")).strip()
        try:
            target = float(payload["target"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("actuator move requires a numeric target") from error

        with self._search_lock:
            if self._search_is_running():
                raise RuntimeError("manual actuator movement is locked during automatic search")
            if self._alignment_acceptance_is_pending():
                raise RuntimeError(
                    "accept the completed alignment or cancel and restore it first"
                )
            if self._point_application_is_running():
                raise RuntimeError(
                    "manual actuator movement is locked while applying an optical point"
                )
            active_group = optical_point_group(self._active_point)
            if active_group == 0:
                raise RuntimeError(
                    "select optical point 1-3 or 4-6 before moving an alignment mount"
                )
            group_name, allowed_roles = self._actuator_group_entry(active_group)
            if role not in allowed_roles:
                raise RuntimeError(
                    f"{role or 'requested actuator'} is locked; {group_name} is active "
                    f"for {self._active_point}"
                )
            unavailable = []
            for allowed_role in allowed_roles:
                lifecycle = self._actuator_lifecycle(
                    self._device_for_role(allowed_role)
                )
                if not lifecycle["ready"]:
                    unavailable.append(allowed_role)
            if unavailable:
                raise RuntimeError(
                    f"Standa pair {active_group} is not initialised; unavailable axes: "
                    + ", ".join(unavailable)
                )
            self._require_confirmed_axis_stop()
            self._search_stop.clear()
            config = dict(self._search_config)
            session_id = str(uuid4())
            self._manual_motion_active = True
            motion_error = None
            try:
                device = self._device_for_role(role)
                if getattr(self, '_alignment_journal', None) is None:
                    self._move_single_axis(device, target, config)
                else:
                    self._move_and_record_manual_axis(device, role, target, config)
            except Exception as error:
                motion_error = str(error)
                raise
            finally:
                self._manual_motion_active = False
                self._record_alignment_event(
                    "manual_move", source="manual", session_id=session_id,
                    point=self._active_point, role=role, requested_position=target,
                    outcome="failed" if motion_error is not None else "completed",
                    error=motion_error,
                )
        return 0

    # Backward compatibility for existing clients and scripts.
    @command(dtype_in=str, dtype_out=int)
    def start_cgc(self, client_token=""):
        configuration = client_token if str(client_token).lstrip().startswith("{") else ""
        return self.start_automatic_search(configuration)

    @command(dtype_in=str, dtype_out=int)
    def stop_cgc(self, client_token=""):
        return self.stop_automatic_search()

    def _search_is_running(self) -> bool:
        return self._search_thread is not None and self._search_thread.is_alive()

    def _point_application_is_running(self) -> bool:
        thread = getattr(self, "_point_application_thread", None)
        return (
            thread is not None
            and thread.is_alive()
        )

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

    @staticmethod
    def _json_object(value) -> Dict:
        try:
            parsed = json.loads(str(value or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    @staticmethod
    def _string_list(value):
        if value in (None, ""):
            return []
        if isinstance(value, str):
            return [value]
        return [str(item) for item in value]

    def _configure_alignment_events(self):
        self._alignment_events_ready = False
        for name in (
            "alignment_session_event_json",
            "alignment_session_event_count",
            "alignment_reference_json",
            "alignment_reference_revision",
            "alignment_pending_reference_json",
            "adaptive_search_model_json",
        ):
            try:
                self.set_change_event(name, True, False)
                self.set_archive_event(name, True, False)
            except Exception as error:
                self.warn_stream(
                    f"Cannot configure LaserPointing session event {name}: {error}"
                )
        self._alignment_events_ready = True

    def _push_alignment_value(self, name, value):
        if not getattr(self, "_alignment_events_ready", False):
            return
        for event_kind in ("change", "archive"):
            try:
                getattr(self, f"push_{event_kind}_event")(name, value)
            except Exception as error:
                self.warn_stream(
                    f"Cannot push {event_kind} event for {name}: {error}"
                )

    def _persist_alignment_properties(self, properties):
        """Write durable session data to the Tango database.

        The Tango database is the authoritative persistent store available to
        the device today. HDB++ can additionally retain every pushed event
        after its Linux acceptance environment is activated.
        """

        get_name = getattr(self, "get_name", None)
        if get_name is None:
            # Unit-test instances are intentionally created without Tango's
            # DeviceImpl. They still exercise the in-memory lifecycle.
            return
        Database().put_device_property(get_name(), properties)

    def _record_alignment_event(self, event_type: str, **details):
        event = {
            "event_type": str(event_type),
            "source": "automatic",
            "session_id": getattr(self, "_search_session_id", ""),
            "status": getattr(self, "_search_status", "idle"),
            "recorded_at_utc": self._utc_now(),
            **details,
        }
        encoded = json.dumps(event, separators=(",", ":"), sort_keys=True)
        lock = getattr(self, "_alignment_event_lock", None)
        if lock is None:
            lock = Lock()
            self._alignment_event_lock = lock
        with lock:
            history = [*getattr(self, "_alignment_session_events", []), encoded]
            try:
                self._persist_alignment_properties({
                    "alignment_session_events_property": history,
                })
            except Exception as error:
                self.warn_stream(
                    f"Could not persist alignment session event: {error}"
                )
            self._alignment_session_events = history
            self._alignment_event_count = len(history)
            self._alignment_event_json = encoded
        self._push_alignment_value("alignment_session_event_json", encoded)
        self._push_alignment_value(
            "alignment_session_event_count", self._alignment_event_count
        )

    def _write_alignment_journal(self, event_type, *, session_id=None, **details):
        journal = getattr(self, '_alignment_journal', None)
        if journal is None:
            return
        try:
            journal.append(dict(event_type=event_type, recorded_at_utc=self._utc_now(),
                session_id=session_id or self._search_session_id, controller=self.get_name(),
                camera=self.ds_dict['Camera'], source=(
                    'manual' if event_type == 'manual_step' else
                    'system' if event_type == 'controller_started' else 'automatic'
                ), **details))
        except Exception as error:
            message = str(error)
            if message != self._alignment_journal_error:
                self.warn_stream(f'Alignment journal write failed: {message}')
            self._alignment_journal_error = message
        else:
            self._alignment_journal_error = ''

    def _manual_image_evidence(self, camera, excluded_frames=()):
        """Take one passive frame; the camera is never started by journaling."""
        try:
            if not camera.read_attribute('isgrabbing').value:
                return {'valid': False, 'reason': 'camera_stopped'}
            readings = camera.read_attributes(['image', 'width', 'height', 'offsetX', 'offsetY',
                'exposure_time', 'gain', 'center_gravity_threshold', 'trigger_mode', 'trigger_delay'])
            profile = {reading.name.lower(): reading.value for reading in readings}
            image = np.asarray(profile.pop('image'))
            frame_id = hashlib.blake2b(image.tobytes(), digest_size=16).hexdigest()
            if frame_id in excluded_frames:
                return {'valid': False, 'reason': 'camera_frame_unchanged', 'frame_id': frame_id}
            from DeviceServers.control.laser_pointing.beam_gaussian import gaussian_beam_overlay
            from DeviceServers.control.laser_pointing.beam_elliptical_symmetry import elliptical_intensity_symmetry
            width, height = int(profile['width']), int(profile['height'])
            threshold = float(profile['center_gravity_threshold'])
            fit = gaussian_beam_overlay(image, threshold, width=width, height=height)
            shape = elliptical_intensity_symmetry(image, fit, threshold, width, height)
            return dict(frame_id=frame_id, profile=profile, valid=bool(fit.get('valid')),
                reason=fit.get('reason'), centre_px=fit.get('centre'),
                symmetry_error_pct=shape['symmetry_error_pct'],
                opposite_asymmetry_pct=shape['opposite_asymmetry_pct'],
                dim_side_xy_pct=shape['dim_side_xy_pct'], symmetry_reason=shape['reason'])
        except Exception as error:
            return {'valid': False, 'reason': str(error)}

    def _move_and_record_manual_axis(self, device, role, target, config):
        point = self._active_point
        before, after, camera = {}, {}, None
        error = None
        initial_readback = final_readback = None
        try:
            initial_readback = self._fresh_position_and_state(device)
            before = self._capture_alignment_state()
            from tango import DeviceProxy, DevSource
            camera = DeviceProxy(self.ds_dict['Camera'])
            camera.set_source(DevSource.DEV)
            camera.set_timeout_millis(250)
        except Exception as read_error:
            before['journal_read_error'] = str(read_error)
            camera = None
        if camera is not None:
            before['image'] = self._manual_image_evidence(camera)
        started = monotonic()
        try:
            self._move_single_axis(device, target, config)
        except Exception as move_error:
            error = str(move_error)
            raise
        finally:
            motion_seconds = monotonic() - started
            try:
                final_readback = self._fresh_position_and_state(device)
                after = self._capture_alignment_state()
                if camera is not None and before['image'].get('frame_id') and error is None:
                    fence = self._manual_image_evidence(camera)
                    if fence.get('frame_id'):
                        self._interruptible_sleep(min(.25, config['camera_frame_wait_s']))
                        after['image'] = self._manual_image_evidence(camera,
                            (before['image']['frame_id'], fence['frame_id']))
            except Exception as read_error:
                after['journal_read_error'] = str(read_error)
            self._write_alignment_journal('manual_step', session_id=uuid4().hex,
                point=point, role=role, requested_position=target, before=before, after=after,
                initial_readback=initial_readback, final_readback=final_readback,
                duration_s=motion_seconds, outcome='failed' if error is not None else 'completed', error=error)

    def _alignment_role_specs(self):
        specs = {}
        for rule in self.controller_rules.values():
            for role, value in rule.items():
                if role in self.ds_dict and role not in specs:
                    specs[role] = value
        return specs

    def _capture_alignment_state(self) -> Dict:
        state = {
            "captured_at_utc": self._utc_now(),
            "active_point": self._active_point,
            "actuators": {},
            "optics": {},
        }
        actuator_roles = []
        for group_index in range(1, len(self.pid_groups) + 1):
            _group_name, roles = self._actuator_group_entry(group_index)
            actuator_roles.extend(roles)
        for role in actuator_roles:
            position, motor_state = self._fresh_position_and_state(
                self._device_for_role(role)
            )
            state["actuators"][role] = {
                "position": position,
                "state": motor_state,
            }

        for role, specification in self._alignment_role_specs().items():
            device = self._device_for_role(role)
            if self._is_flipper_role(role):
                command_state = self._fresh_flipper_command_state(device)
                state["optics"][role] = {
                    "kind": "flipper",
                    "position": -1.0 if command_state == "UP_BLOCKED" else 1.0,
                    "commanded_state": command_state,
                }
            elif isinstance(specification, (list, tuple)) and len(specification) == 2:
                axis = int(specification[0])
                state["optics"][role] = {
                    "kind": "multi_axis",
                    "axis": axis,
                    "position": float(device.read_position_axis(axis)),
                    "state": str(device.get_status_axis(axis)),
                }
            else:
                position, motor_state = self._fresh_position_and_state(device)
                state["optics"][role] = {
                    "kind": "single_axis",
                    "position": position,
                    "state": motor_state,
                }
        return state

    def _alignment_state_mismatches(self, reference: Dict, current: Dict):
        tolerance = max(
            0.05,
            float(getattr(self, "_search_config", {}).get(
                "position_tolerance", 0.05
            )),
        )
        mismatches = []
        for section in ("actuators", "optics"):
            expected_items = reference.get(section, {})
            actual_items = current.get(section, {})
            for role, expected in expected_items.items():
                actual = actual_items.get(role)
                if actual is None:
                    mismatches.append(f"{role} readback is unavailable")
                    continue
                if expected.get("kind") == "flipper":
                    if actual.get("commanded_state") != expected.get("commanded_state"):
                        mismatches.append(
                            f"{role} is {actual.get('commanded_state')}, "
                            f"expected {expected.get('commanded_state')}"
                        )
                    continue
                try:
                    delta = abs(
                        float(actual["position"]) - float(expected["position"])
                    )
                except (KeyError, TypeError, ValueError):
                    mismatches.append(f"{role} position is unavailable")
                    continue
                if delta > tolerance:
                    mismatches.append(
                        f"{role} moved by {delta:.3f} (limit {tolerance:.3f})"
                    )
        return mismatches

    def _restore_alignment_state(self, state: Dict, config: Dict):
        if not state:
            raise RuntimeError("the automatic search baseline was not captured")
        self._search_status = "restoring"
        self._search_progress = {
            "phase": "restoring_initial_state",
            "session_id": self._search_session_id,
            "message": "Restoring pre-search Standa and optical readbacks",
        }
        self._record_alignment_event("restore_started")

        # Cancellation has reached the worker. Clear it only for the bounded
        # rollback operations; no search evaluation can resume from here.
        self._search_stop.clear()
        self._search_pause.clear()
        for role, snapshot in state.get("actuators", {}).items():
            self._search_progress.update({
                "restoring_role": role,
                "message": f"Restoring {role} to {snapshot['position']}",
            })
            self._move_single_axis(
                self._device_for_role(role), float(snapshot["position"]), config
            )

        # Restore apertures before translation/waveplate axes and flippers.
        optics = list(state.get("optics", {}).items())
        optics.sort(key=lambda item: (
            0 if "diaphragm" in item[0].lower() else
            1 if item[1].get("kind") == "multi_axis" else
            3 if item[1].get("kind") == "flipper" else 2
        ))
        for role, snapshot in optics:
            self._search_progress.update({
                "restoring_role": role,
                "message": f"Restoring {role} to {snapshot['position']}",
            })
            device = self._device_for_role(role)
            if snapshot.get("kind") == "multi_axis":
                self._move_multi_axis(
                    device,
                    [snapshot["axis"], snapshot["position"]],
                    config,
                )
            elif snapshot.get("kind") == "flipper":
                result = device.move_axis_abs(float(snapshot["position"]))
                command_error = self._command_error(result)
                if command_error:
                    raise RuntimeError(f"{role}: {command_error}")
                expected = str(snapshot.get("commanded_state", ""))
                actual = self._fresh_flipper_command_state(device)
                if expected and actual != expected:
                    raise RuntimeError(
                        f"{role} restored to {actual}, expected {expected}"
                    )
            else:
                self._move_single_axis(device, float(snapshot["position"]), config)
        self._active_point = str(state.get("active_point", ""))
        self._search_progress = {
            "phase": "restored_initial_state",
            "session_id": self._search_session_id,
            "message": "Cancelled alignment; restored the complete pre-search state",
            "restored_state": state,
        }
        self._search_status = "cancelled and restored"
        self._record_alignment_event("initial_state_restored")

    def _store_pending_reference(self, candidate: Dict):
        encoded = json.dumps(candidate, separators=(",", ":"), sort_keys=True)
        self._persist_alignment_properties({
            "alignment_pending_reference_property": encoded,
        })
        self._alignment_pending_reference = candidate
        self._push_alignment_value("alignment_pending_reference_json", encoded)

    def _clear_pending_reference(self):
        self._persist_alignment_properties({
            "alignment_pending_reference_property": "{}",
        })
        self._alignment_pending_reference = {}
        self._push_alignment_value("alignment_pending_reference_json", "{}")

    def _restore_completed_alignment_worker(self, baseline: Dict, config: Dict):
        try:
            self._restore_alignment_state(baseline, config)
            self._clear_pending_reference()
        except AxisStopUnconfirmed as error:
            self._publish_axis_stop_error(error)
        except Exception as error:
            self._search_status = f"restore failed: {error}"
            self._search_progress = {
                "phase": "restore_failed",
                "session_id": self._search_session_id,
                "message": str(error),
            }
            self._record_alignment_event("restore_failed", error=str(error))
            self.error(
                f"Could not restore rejected LaserPointing alignment: {error}"
            )
        finally:
            self.cgc = False
            self._search_pause.clear()

    def _alignment_acceptance_is_pending(self) -> bool:
        return bool(getattr(self, "_alignment_pending_reference", {}))

    @staticmethod
    def _normalise_search_config(value) -> Dict:
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, dict):
            raise ValueError("automatic search configuration must be a JSON object")
        config = dict(DEFAULT_SEARCH_CONFIG)
        config.update(value)

        mode = str(config["mode"]).lower().strip()
        if mode not in ("medium", "sensitive", "staged", *CAPTURE_SEARCH_MODES):
            raise ValueError("mode must be medium, sensitive, staged, capture_staged, or source_staged")
        config["mode"] = mode
        if mode == "source_staged":
            if config["source_aperture_target_pct"] is not None or config["restore_point"]:
                raise ValueError("source_staged sets its own DM steps and retains the final optical state")
            if config["point_pairs"] or config["source_aperture_role"] != "MainLaserDiaphragm1":
                raise ValueError("source_staged requires the registered Pointing 1 points and main diaphragm")
            config.update(alignment_objective="centering", centering_strategy="learned_response",
                          centering_check_aperture_pair=True, fast_alignment=True,
                          centre_model="gaussian_2d")
        if config["centre_model"] not in ("gaussian_2d", "gaussian_radial"):
            raise ValueError("centre_model must be gaussian_2d or gaussian_radial")
        if not isinstance(config["fast_alignment"], bool):
            raise ValueError("fast_alignment must be boolean")
        config["response_measurement_noise_px"] = finite_nonnegative(
            config["response_measurement_noise_px"], "response_measurement_noise_px")

        config["alignment_objective"] = str(config["alignment_objective"]).strip().lower()
        if config["alignment_objective"] not in ("roundness", "centering"):
            raise ValueError("alignment_objective must be roundness or centering")
        for name in ("centering_tolerance_px", "centering_minimum_improvement_px",
                     "confirmation_noise_multiplier", "ellipticity_tolerance_pct"):
            config[name] = finite_nonnegative(config[name], name)
        repeats = config["measurement_repetitions"]
        if isinstance(repeats, bool) or int(repeats) != float(repeats) or not 3 <= int(repeats) <= 5:
            raise ValueError("measurement_repetitions must be an integer between 3 and 5")
        config["measurement_repetitions"] = int(repeats)
        if not isinstance(config["centering_check_aperture_pair"], bool):
            raise ValueError("centering_check_aperture_pair must be boolean")
        source_role = str(config["source_aperture_role"]).strip()
        if not source_role.lower().startswith("mainlaserdiaphragm"):
            raise ValueError("source_aperture_role must name a main laser diaphragm")
        config["source_aperture_role"] = source_role
        source_target = config["source_aperture_target_pct"]
        if source_target is not None:
            if isinstance(source_target, bool):
                raise ValueError("source_aperture_target_pct must be between 0 and 100 (excluding 0)")
            source_target = float(source_target)
            if not isfinite(source_target) or not 0 < source_target <= 100:
                raise ValueError("source_aperture_target_pct must be between 0 and 100 (excluding 0)")
            config["source_aperture_target_pct"] = source_target

        strategy = str(config["centering_strategy"]).strip().lower()
        if strategy not in ("pattern", "learned_response"):
            raise ValueError("centering_strategy must be pattern or learned_response")
        if strategy == "learned_response" and config["alignment_objective"] != "centering":
            raise ValueError("learned_response requires centering objective")
        if strategy == "learned_response" and mode in ("medium", "sensitive", "staged"):
            config.update(fast_alignment=True, centering_check_aperture_pair=True, centre_model="gaussian_2d")
        config["centering_strategy"] = strategy
        if config['shape_metric'] not in ('none','elliptical_intensity'):
            raise ValueError('shape_metric must be none or elliptical_intensity')
        config['symmetry_minimum_improvement_pct'] = finite_nonnegative(
            config['symmetry_minimum_improvement_pct'], 'symmetry_minimum_improvement_pct')
        if config['shape_metric'] == 'elliptical_intensity':
            if strategy != 'learned_response' or config['alignment_objective'] != 'centering':
                raise ValueError('elliptical_intensity requires learned Gaussian centering')
            config.update(fast_alignment=True,centre_model='gaussian_2d',centering_check_aperture_pair=True)
        for name in ("response_probe_step", "response_maximum_condition"):
            if isinstance(config[name], bool) or not isfinite(float(config[name])) or float(config[name]) <= 0:
                raise ValueError(f"{name} must be positive and finite")
            config[name] = float(config[name])
        for name in (
            "initial_step",
            "minimum_step",
            "radius",
            "tolerance_px",
            "roundness_tolerance_pct",
            "minimum_improvement_px",
            "unchanged_response_tolerance_px",
            "sample_interval_s",
            "camera_frame_wait_s",
            "motion_timeout_s",
            "motion_poll_s",
            "position_tolerance",
            "adaptive_min_step",
            "adaptive_backoff",
            "adaptive_growth",
            "aperture_drift_weight",
            "group_plateau_min_improvement_pct",
            "stagnation_min_improvement_pct",
        ):
            config[name] = float(config[name])
        for name in (
            "probe_repetitions",
            "max_evaluations",
            "max_cycles",
            "samples",
            "invalid_frame_retries",
            "position_stable_reads",
            "aperture_sweep_positions",
            "aperture_cycle_count",
            "aperture_samples",
            "group_plateau_probe_limit",
            "stagnation_pass_limit",
        ):
            config[name] = int(config[name])

        if not isinstance(config["step_schedule"], (list, tuple)):
            raise ValueError("step_schedule must be a JSON list")
        config["step_schedule"] = [float(step) for step in config["step_schedule"]]
        if not config["step_schedule"]:
            raise ValueError("step_schedule cannot be empty")
        config["initial_step"] = config["step_schedule"][0]
        config["minimum_step"] = config["step_schedule"][-1]

        SearchParameters(
            initial_step=config["initial_step"],
            minimum_step=config["minimum_step"],
            tolerance_px=config["roundness_tolerance_pct"],
            max_evaluations=config["max_evaluations"],
            minimum_improvement_px=config["minimum_improvement_px"],
            step_schedule=tuple(config["step_schedule"]),
            probe_repetitions=config["probe_repetitions"],
            unchanged_response_tolerance_px=config[
                "unchanged_response_tolerance_px"
            ],
        ).validate()
        if config["radius"] <= 0:
            raise ValueError("radius must be positive")
        if config["max_cycles"] < 1:
            raise ValueError("max_cycles must be at least 1")
        if config["samples"] < 1 or config["samples"] > 5:
            raise ValueError("samples must be between 1 and 5")
        if config['shape_metric'] == 'elliptical_intensity' and config['samples'] < 3:
            raise ValueError('elliptical_intensity requires at least three fresh samples')
        if config["invalid_frame_retries"] < 0:
            raise ValueError("invalid_frame_retries cannot be negative")
        if config["sample_interval_s"] < 0 or config["camera_frame_wait_s"] < 0:
            raise ValueError("camera measurement times cannot be negative")
        if config["motion_timeout_s"] <= 0 or config["motion_poll_s"] <= 0:
            raise ValueError("motion timeout and poll interval must be positive")
        if config["position_tolerance"] < 0:
            raise ValueError("position_tolerance cannot be negative")
        if config["position_stable_reads"] < 1:
            raise ValueError("position_stable_reads must be at least 1")
        if not isinstance(config["groups"], list):
            raise ValueError("groups must be a JSON list")
        if not isinstance(config["point_pairs"], dict):
            raise ValueError("point_pairs must be a JSON object")
        config["adaptive_learning"] = bool(config["adaptive_learning"])
        config["aperture_sweep_enabled"] = bool(
            config["aperture_sweep_enabled"]
        )
        if config["adaptive_min_step"] <= 0:
            raise ValueError("adaptive_min_step must be positive")
        if not 0 < config["adaptive_backoff"] < 1:
            raise ValueError("adaptive_backoff must be between zero and one")
        if config["adaptive_growth"] < 1:
            raise ValueError("adaptive_growth must be at least one")
        if not isinstance(config["point_step_limits"], dict):
            raise ValueError("point_step_limits must be a JSON object")
        config["point_step_limits"] = {
            str(point).strip().lower(): float(limit)
            for point, limit in config["point_step_limits"].items()
        }
        if any(limit <= 0 for limit in config["point_step_limits"].values()):
            raise ValueError("point_step_limits values must be positive")
        if not isinstance(config["point_probe_repetitions"], dict):
            raise ValueError("point_probe_repetitions must be a JSON object")
        config["point_probe_repetitions"] = {
            str(point).strip().lower(): int(repetitions)
            for point, repetitions in config["point_probe_repetitions"].items()
        }
        if any(
            repetitions < 1
            for repetitions in config["point_probe_repetitions"].values()
        ):
            raise ValueError(
                "point_probe_repetitions values must be at least one"
            )
        if config["aperture_sweep_positions"] < 2:
            raise ValueError("aperture_sweep_positions must be at least two")
        if config["aperture_cycle_count"] < 1:
            raise ValueError("aperture_cycle_count must be at least one")
        if not 1 <= config["aperture_samples"] <= 3:
            raise ValueError("aperture_samples must be between one and three")
        if config["aperture_drift_weight"] < 0:
            raise ValueError("aperture_drift_weight cannot be negative")
        if config["group_plateau_probe_limit"] < 1:
            raise ValueError("group_plateau_probe_limit must be at least one")
        if config["group_plateau_min_improvement_pct"] < 0:
            raise ValueError(
                "group_plateau_min_improvement_pct cannot be negative"
            )
        if config["stagnation_pass_limit"] < 2:
            raise ValueError("stagnation_pass_limit must be at least two")
        if config["stagnation_min_improvement_pct"] < 0:
            raise ValueError(
                "stagnation_min_improvement_pct cannot be negative"
            )
        # Flippers are not part of optical-point application, so legacy
        # camera-verified flipper entries from the Tango database are ignored.
        config["camera_verified_roles"] = []
        config["restore_point"] = str(config["restore_point"]).strip()
        return config

    def _prepare_search_axes(self, stages):
        """Prepare the selected controller's X/Y mounts in worker order.

        Ready mounts are only read. Unready mounts receive one normal turn_on,
        which opens their transport and reads position; no homing is requested.
        A failed axis stops preparation before any search or optical motion.
        """
        selected = []
        for _stage_name, pairs in stages:
            for group_name, _points in pairs:
                if group_name not in selected:
                    selected.append(group_name)
        completed = []
        for group_name in selected:
            roles = self._actuator_roles_for_group(group_name)
            for index, role in enumerate(roles, start=1):
                self._raise_if_cancelled()
                device = self._device_for_role(role)
                lifecycle = self._actuator_lifecycle(device)
                if self._state_is_moving(lifecycle["state"]) or "RUNNING" in lifecycle["state"]:
                    raise RuntimeError(f"{role} is already moving; automatic search was not started")
                self._search_progress = {
                    **self._search_progress,
                    "phase": "preparing_axes", "group": group_name, "role": role,
                    "axis_index": index, "axis_count": len(roles),
                    "completed": list(completed),
                    "message": f"Preparing {role} ({index}/{len(roles)})",
                }
                self._actuator_initialization_status = dict(self._search_progress)
                if not lifecycle["ready"]:
                    error = self._command_error(device.turn_on())
                    lifecycle = self._actuator_lifecycle(device)
                    if error or not lifecycle["ready"]:
                        detail = error or lifecycle["detail"] or lifecycle["state"]
                        self._actuator_initialization_status = {
                            **self._actuator_initialization_status, "phase": "failed",
                            "message": f"{role} did not initialise: {detail}",
                        }
                        raise RuntimeError(self._actuator_initialization_status["message"])
                completed.append(role)
        self._actuator_initialization_status = {
            "phase": "complete", "completed": completed,
            "message": "Automatic-search mounts are ready",
        }

    def _prepare_source_aperture(self, config):
        target = config.get("source_aperture_target_pct")
        if target is None:
            return
        role = config["source_aperture_role"]
        if role not in self.ds_dict or not self._is_main_aperture_role(role):
            raise ValueError(f"Source diaphragm {role!r} is not registered")
        self._raise_if_cancelled()
        self._search_progress = {
            **self._search_progress, "phase": "preparing_source_aperture",
            "optical_role": role, "optical_target": target,
            "message": f"Setting DM to {target:g}%; numbered points will keep this opening",
        }
        self._move_single_axis(self._device_for_role(role), float(target), config)

    def _capture_search_context(self, config):
        environment = self._current_response_environment(config)
        fingerprint = {"environment": environment, "rules": self.controller_rules,
                       "objective": config["alignment_objective"],
                       "strategy": config["centering_strategy"],
                       "centre_model": config["centre_model"],
                       "shape_metric": config.get('shape_metric','none'),
                       "estimator_version": RADIAL_CENTRE_VERSION if config["centre_model"] == "gaussian_radial" else "gaussian_2d_v1"}
        if config.get('shape_metric') == 'elliptical_intensity':
            from DeviceServers.control.laser_pointing.beam_elliptical_symmetry import ELLIPTICAL_SYMMETRY_VERSION
            fingerprint['shape_metric_version'] = ELLIPTICAL_SYMMETRY_VERSION
        self._search_context_id = hashlib.sha256(json.dumps(
            fingerprint, sort_keys=True,
        ).encode()).hexdigest()[:16]
        if config["centering_strategy"] == "learned_response":
            self._learned_context_baseline = environment

    def _begin_source_stage(self, stage, point, config, previous_source):
        # Both diagnostic irises are open before attributing any loss to DM.
        self._apply_point(point, config)
        self._coarse_aperture_specs = {}
        target = stage["target_pct"]
        role = config["source_aperture_role"]
        self._prepare_source_aperture({**config, "source_aperture_target_pct": target})
        self._capture_search_context(config)
        stage["actual_pct"] = self._learned_context_baseline["source_position"]
        try:
            self._measure_point(point, config)
        except LaserNotVisible as error:
            stage.update(status="beam_unavailable", error=str(error))
            if previous_source is not None:
                self._prepare_source_aperture({**config, "source_aperture_target_pct": previous_source})
                stage["restored_pct"] = self._fresh_position_and_state(self._device_for_role(role))[0]
                try:
                    self._measure_point(point, config)
                except LaserNotVisible as recovery_error:
                    stage.update(recovered=False, recovery_error=str(recovery_error))
                else:
                    stage["recovered"] = True
            return False
        self._assert_learned_context_unchanged(config)
        stage["status"] = "aligning"
        return True

    def _automatic_search_worker(self, config: Dict):
        results = []
        verification = []
        journal_started = monotonic()
        self._write_alignment_journal('search_started', config=config)
        source_staged = config.get("mode") == "source_staged"
        capture_mode = (config.get("mode") in CAPTURE_SEARCH_MODES
                        or (config.get('alignment_objective') == 'centering'
                            and config.get('centering_strategy') == 'learned_response'))
        self._source_alignment_stages = []
        try:
            self._validate_shape_alignment_layout(config)
            self._alignment_frame_hashes = deque(maxlen=64)
            self._capture_stage_active = False
            self._coarse_aperture_specs = {}
            self._aperture_capture_trace = {}
            self._search_context_id = None
            self._learned_context_baseline = None
            stages = self._point_stages(config)
            self._validate_camera_verified_roles(config, stages)
            config["_camera_verified_roles_validated"] = True
            self._prepare_search_axes(stages)
            self._search_initial_state = self._capture_alignment_state()
            self._search_progress = {
                **self._search_progress,
                "phase": "baseline_captured",
                "initial_state": self._search_initial_state,
                "message": "Captured pre-search state; starting alignment",
            }
            self._record_alignment_event(
                "search_started", initial_state=self._search_initial_state
            )
            self._prepare_source_aperture(config)
            if capture_mode and not source_staged:
                camera_profile = self._fresh_camera_values(
                    self.devices[self.ds_dict["Camera"]], "width", "height", "offsetX", "offsetY",
                    "exposure_time", "gain", "center_gravity_threshold",
                )
                source = self._fresh_position_and_state(
                    self._device_for_role(config["source_aperture_role"])
                )[0]
                fingerprint = {"camera": camera_profile, "source": source,
                               "rules": self.controller_rules, "objective": config["alignment_objective"],
                               "shape_metric": config.get('shape_metric','none')}
                if config.get("centering_strategy") == "learned_response":
                    # The old scalar roundness/pattern heuristic is not a
                    # calibration of a signed image-response residual.
                    fingerprint.update(strategy="learned_response", centre_model=config["centre_model"],
                                       residual=RADIAL_CENTRE_VERSION if config["centre_model"] == "gaussian_radial" else "gaussian_2d_v1")
                if config.get('shape_metric') == 'elliptical_intensity':
                    from DeviceServers.control.laser_pointing.beam_elliptical_symmetry import ELLIPTICAL_SYMMETRY_VERSION
                    fingerprint['shape_metric_version'] = ELLIPTICAL_SYMMETRY_VERSION
                self._search_context_id = hashlib.sha256(json.dumps(
                    fingerprint, sort_keys=True,
                ).encode()).hexdigest()[:16]
                if config.get("centering_strategy") == "learned_response":
                    self._learned_context_baseline = self._current_response_environment(config)
            # Route S1/S2 and apply the first optical state before testing beam
            # visibility. A dark camera on the other screen is not a prerequisite
            # for pressing Start; the worker must select its registered route.
            self._apply_point(stages[0][1][0][1][0], config)
            camera = self.devices[self.ds_dict["Camera"]]
            try:
                if not bool(camera.isgrabbing):
                    camera.start_grabbing()
            except Exception as error:
                raise RuntimeError(f"could not start camera acquisition: {error}")

            converged = False
            stopped_for_stagnation = False
            completed_passes = 0
            stagnant_passes = 0
            best_verification_error = float("inf")
            search_origins = {}
            # Keep the best measured position across motor-step passes. A
            # finer pass can be noisier than a coarse pass; it must not leave
            # the hardware at a demonstrably worse position merely because
            # each bounded search has its own local result object.
            self._search_stage_bests = {}
            stage_plan = [[stage] for stage in stages] if capture_mode else [stages]
            previous_source = None
            base_config = config
            for stage_index, active_stages in enumerate(stage_plan):
                config = base_config
                if capture_mode and config.get('fast_alignment'):
                    schedule = base_config['step_schedule']
                    stage_name = active_stages[0][0]
                    cap_index = {'coarse_check': 0, 'capture': 0, 'medium': 1, 'sensitive': 2}.get(
                        stage_name, stage_index - (1 if source_staged else 0))
                    cap = schedule[min(max(cap_index, 0), len(schedule)-1)]
                    config = {**base_config, 'step_schedule': [cap]}
                if source_staged and stage_index == 0:
                    config = {**config, 'centering_tolerance_px': 10.0}
                if source_staged or self._coupled_fast_alignment(config):
                    stage_name = active_stages[0][0]
                    preliminary = (stage_name != 'sensitive' if stage_name in ('coarse_check','capture','medium','sensitive')
                                   else stage_index < len(stage_plan)-1)
                    config = {**config, "_allow_aperture_clearance": preliminary}
                converged = False
                stopped_for_stagnation = False
                completed_passes = stagnant_passes = 0
                best_verification_error = float("inf")
                self._capture_stage_active = capture_mode
                if self._capture_stage_active:
                    self._aperture_capture_trace["stage"] = active_stages[0][0]
                    config["aperture_samples"] = config["samples"]
                if source_staged:
                    stage_name, pairs = active_stages[0]
                    stage = {"stage": stage_name, "purpose": "alignment",
                             "target_pct": SOURCE_ALIGNMENT_STEPS_PCT[stage_index],
                             "motor_step_limit": config['step_schedule'][0],
                             "centering_tolerance_px": config['centering_tolerance_px'],
                             "status": "checking_beam"}
                    self._source_alignment_stages.append(stage)
                    if not self._begin_source_stage(stage, pairs[0][1][-1], config, previous_source):
                        self._search_status = "stopped; beam unavailable at source step"
                        message = f"No usable spot at DM {stage['target_pct']:g}%: {stage['error']}"
                        if stage.get("recovered"):
                            message += f". Spot confirmed again at DM {stage['restored_pct']:g}%"
                        self._search_progress = {
                            "phase": "stopped_source_beam_unavailable", "converged": False,
                            "verification": verification, "results": results, "acceptance_required": False,
                            "message": message,
                        }
                        self._record_alignment_event("source_stage_beam_unavailable", source_stage=stage)
                        return
                for cycle in range(1, config["max_cycles"] + 1):
                    for motor_step in config["step_schedule"]:
                        for stage_name, point_pairs in active_stages:
                            if source_staged:
                                stage["status"] = "aligning"
                            for group_name, point_pair in point_pairs:
                                self._raise_if_cancelled()
                                if capture_mode:
                                    self._prepare_capture_interval(group_name, point_pair, config, stage_name)
                                result = self._optimise_group(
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
                        verification = self._verify_search_pairs(active_stages[-1][1], config)
                        self._search_progress = {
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
                            verification_error = max(
                                float(item["centering_worst_px"] if config.get("alignment_objective") == "centering"
                                      else item["roundness_error_pct"])
                                for item in verification
                            )
                            minimum_improvement = float(
                                config["centering_minimum_improvement_px"]
                                if config.get("alignment_objective") == "centering"
                                else config.get("stagnation_min_improvement_pct", 5.0))
                            if (
                                verification_error
                                < best_verification_error - minimum_improvement
                            ):
                                best_verification_error = verification_error
                                # The improving pass begins a new plateau series.
                                stagnant_passes = 1
                            else:
                                stagnant_passes += 1
                            self._search_progress.update({
                                "completed_passes": completed_passes,
                                "stagnant_passes": stagnant_passes,
                                "stagnation_pass_limit": int(config.get(
                                    "stagnation_pass_limit", 5
                                )),
                                "verification_error_pct": verification_error,
                                "best_verification_error_pct": (
                                    best_verification_error
                                ),
                            })
                            if stagnant_passes >= int(config.get(
                                "stagnation_pass_limit", 5
                            )):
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
                self._search_status = ("finished; no centering improvement" if config.get("alignment_objective") == "centering"
                                       else "finished; no roundness improvement")
                self._search_progress = {
                    **self._search_progress,
                    "phase": "stopped_no_improvement",
                    "converged": False,
                    "verification": verification,
                    "results": results,
                    "session_id": self._search_session_id,
                    "acceptance_required": False,
                    "current_alignment_kept": True,
                    "message": (
                        "Stopped after "
                        f"{stagnant_passes} complete near/far passes without "
                        f"meaningful {config['alignment_objective']} improvement; current best "
                        "alignment is kept"
                    ),
                }
                self._record_alignment_event(
                    "search_stopped_no_improvement",
                    converged=False,
                    completed_passes=completed_passes,
                    stagnant_passes=stagnant_passes,
                    best_verification_error_pct=best_verification_error,
                )
                return

            restore_point = config["restore_point"]
            if restore_point:
                if restore_point not in self.controller_rules:
                    raise ValueError(f"unknown restore_point {restore_point!r}")
                self._apply_point(restore_point, config)

            centering_verified = converged
            symmetry_review = any(item.get('score_metric') == 'symmetry_error_pct' for item in results)
            if symmetry_review:
                # A local intensity plateau/budget is not a universal optical
                # quality target. Preserve measured centre verification but
                # leave this experimental result for operator review.
                converged = False

            self._search_progress = {
                "phase": "finished" if converged else "not_converged",
                "alignment_objective": config.get("alignment_objective", "roundness"),
                "centering_converged": centering_verified if config.get("alignment_objective") == "centering" else None,
                "symmetry_result_requires_review": symmetry_review,
                "ellipticity_passed": (all(v["ellipticity_passed"] for v in verification)
                                       if config.get("alignment_objective") == "centering" and verification else None),
                "converged": converged,
                "verification": verification,
                "results": results,
                "session_id": self._search_session_id,
                "acceptance_required": True,
            }
            self._raise_if_cancelled()
            candidate = self._capture_alignment_state()
            if self._coupled_fast_alignment(config) and centering_verified:
                self._assert_verified_alignment_mirrors(self._verified_mirror_pose, config, candidate)
                candidate['verified_mirrors'] = dict(self._verified_mirror_pose)
            self._raise_if_cancelled()
            candidate.update({
                "session_id": self._search_session_id,
                "completed_at_utc": self._utc_now(),
                "converged": converged,
                "centering_verified": centering_verified,
                "symmetry_result_requires_review": symmetry_review,
                "verification": verification,
                "initial_state": self._search_initial_state,
                "search_config": {k:v for k,v in base_config.items() if not k.startswith('_')},
                "final_effective_config": dict(config),
            })
            if source_staged:
                candidate["source_stages"] = self._source_alignment_stages
            self._store_pending_reference(candidate)
            if converged:
                revision = self._accept_pending_alignment_reference({
                    "client": "automatic-search",
                    "automatic": True,
                })
                self._search_status = "finished"
                self._search_progress = {
                    **self._search_progress,
                    "phase": "finished",
                    "acceptance_required": False,
                    "accepted_reference_revision": revision,
                    "message": (
                        f"Reference r{revision} saved automatically"
                    ),
                }
                self._record_alignment_event(
                    "search_completed",
                    converged=True,
                    acceptance_required=False,
                    reference_revision=revision,
                )
            else:
                self._search_status = ("local symmetry result; awaiting operator decision" if symmetry_review
                                       else "not converged; awaiting operator decision")
                self._record_alignment_event(
                    "search_completed",
                    converged=False,
                    acceptance_required=True,
                )
        except SearchCancelled:
            if self._restore_on_cancel and not self._search_initial_state:
                self._search_status = "cancelled before optical motion"
                self._search_progress = {
                    "phase": "cancelled_before_motion",
                    "message": "Startup preparation cancelled before optical motion",
                }
                self._record_alignment_event("search_cancelled_before_motion")
            elif self._restore_on_cancel:
                try:
                    self._restore_alignment_state(self._search_initial_state, config)
                except AxisStopUnconfirmed as error:
                    self._publish_axis_stop_error(error)
                except Exception as restore_error:
                    self._search_progress = {
                        "phase": "restore_failed",
                        "message": str(restore_error),
                        "results": results,
                        "session_id": self._search_session_id,
                    }
                    self._search_status = f"restore failed: {restore_error}"
                    self._record_alignment_event(
                        "restore_failed", error=str(restore_error)
                    )
                    self.error(
                        f"Automatic laser-pointing cancellation could not restore "
                        f"its initial state: {restore_error}"
                    )
            else:
                self._active_point = ""
                self._actuator_initialization_status = {
                    "phase": "point_application_cancelled",
                    "group": 0,
                    "message": "Search stopped; select an optical point to use the mounts",
                }
                self._search_progress = {
                    "phase": "cancelled_keep_current",
                    "results": results,
                    "session_id": self._search_session_id,
                    "message": (
                        "Automatic search stopped at the current positions"
                    ),
                }
                self._search_status = "cancelled; current alignment kept"
                self._record_alignment_event("search_cancelled_keep_current")
        except AxisStopUnconfirmed as error:
            self._publish_axis_stop_error(error)
        except ApertureResidualUnidentified as error:
            self._search_progress = {
                "phase": "geometry_not_identifiable", "beam_visible": True,
                "message": str(error), "results": results,
            }
            self._search_status = f"geometry not identifiable: {error}"
            self._record_alignment_event("geometry_not_identifiable", error=str(error), beam_visible=True)
            self.warn(f"Automatic search stopped without a geometrically identifiable aperture residual: {error}", True)
        except LaserNotVisible as error:
            self._search_progress = {
                "phase": "laser_not_visible",
                "message": str(error),
                "results": results,
            }
            self._search_status = f"laser not visible: {error}"
            self._record_alignment_event(
                "laser_not_visible", error=str(error)
            )
            self.warn(f"Automatic laser-pointing search stopped: {error}", True)
        except Exception as error:
            self._search_progress = {
                "phase": "error",
                "message": str(error),
                "results": results,
            }
            self._search_status = f"error: {error}"
            self._record_alignment_event("search_failed", error=str(error))
            self.error(f"Automatic laser-pointing search failed: {error}")
        finally:
            if self._source_alignment_stages:
                last_stage = self._source_alignment_stages[-1]
                if last_stage["status"] in ("checking_beam", "aligning", "verifying", "observing"):
                    last_stage.update(status="interrupted", end_phase=self._search_progress.get("phase"))
            self.cgc = False
            self._search_pause.clear()
            self._pause_active = False
            self._write_alignment_journal('search_finished', outcome=self._search_status,
                duration_s=monotonic() - journal_started, observations=len(getattr(self, '_search_history', [])),
                verification=verification)

    def _point_stages(self, config: Dict):
        sensitive_pairs = []
        for group_name, pair in self.pid_groups.items():
            if len(pair) != 2:
                raise ValueError(f"{group_name} must contain exactly two points")
            sensitive_pairs.append((group_name, tuple(pair)))

        custom_pairs = config["point_pairs"]
        if custom_pairs:
            sensitive_pairs = []
            for group_name, pair in custom_pairs.items():
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise ValueError(f"point_pairs[{group_name!r}] must have two points")
                sensitive_pairs.append((group_name, tuple(pair)))

        selected = set(config["groups"])
        if selected:
            sensitive_pairs = [item for item in sensitive_pairs if item[0] in selected]
            missing = selected.difference(name for name, _pair in sensitive_pairs)
            if missing:
                raise ValueError(f"unknown search groups: {sorted(missing)}")
        if not sensitive_pairs:
            raise ValueError("no automatic-search groups are configured")

        if custom_pairs:
            for _group_name, pair in sensitive_pairs:
                for point in pair:
                    if point not in self.controller_rules:
                        raise ValueError(f"unknown controller point {point!r}")
            return [("custom", sensitive_pairs)]

        medium_pairs = [
            (group_name, (pair[0], self._less_sensitive_point(pair[1])))
            for group_name, pair in sensitive_pairs
        ]
        for _group_name, pair in medium_pairs + sensitive_pairs:
            for point in pair:
                if point not in self.controller_rules:
                    raise ValueError(f"unknown controller point {point!r}")

        if config["mode"] in CAPTURE_SEARCH_MODES:
            if any(str(role).lower().startswith("translationstage") for role in self.ds_dict):
                raise ValueError("coarse iris capture is available for Laser Pointing 1 only")
            if config["mode"] == "source_staged":
                sensitive_pairs.sort(key=lambda item: optical_point_group(item[1][-1]))
                if [optical_point_group(pair[-1]) for _, pair in sensitive_pairs] != [1, 2]:
                    raise ValueError("source_staged requires both Pointing 1 diaphragm groups")
                for index, (group, pair) in enumerate(sensitive_pairs, start=1):
                    expected_axes = {f"ActuatorX{index}", f"ActuatorY{index}"}
                    if optical_point_group(pair[0]) != index or set(self._actuator_roles_for_group(group)) != expected_axes:
                        raise ValueError(f"source_staged requires D{index} paired with M{index}")
                required = ("MainLaserDiaphragm1", "CrimpingDiaphragm1", "CrimpingDiaphragm2", "Shutter1")
                if any(role not in self.ds_dict for role in required) or len({self.ds_dict[role] for role in required}) != len(required):
                    raise ValueError("source_staged requires distinct registered DM, D1, D2, and S1 devices")
                medium_pairs.sort(key=lambda item: optical_point_group(item[1][-1]))
                for _, points in medium_pairs + sensitive_pairs:
                    for point in points:
                        if float(self.controller_rules[point].get("Shutter1", 0.0)) != -1.0:
                            raise ValueError(f"source_staged requires S1 raised at {point}")
            coarse_pairs = [(group, (pair[0], pair[0])) for group, pair in sensitive_pairs]
            if config["mode"] == "source_staged":
                return [("coarse_check", coarse_pairs), ("capture", coarse_pairs),
                        ("medium", medium_pairs), ("sensitive", sensitive_pairs)]
            return [("capture", coarse_pairs), ("medium", medium_pairs), ("sensitive", sensitive_pairs)]
        if config["mode"] == "medium":
            return [("medium", medium_pairs)]
        if config["mode"] == "staged":
            return [("medium", medium_pairs), ("sensitive", sensitive_pairs)]
        return [("sensitive", sensitive_pairs)]

    def _validate_camera_verified_roles(self, config: Dict, stages) -> None:
        """Allow a visible beam to stand in for static shutter readback.

        This exception is deliberately narrow: the explicitly named role must
        be a shutter/flipper, must occur in every point used by the run, and
        must have one identical target throughout the sequence.  It therefore
        cannot bypass a shutter transition that selects another optical path.
        """

        roles = config.get("camera_verified_roles", [])
        if not roles:
            return

        points = []
        for _stage_name, point_pairs in stages:
            for _group_name, point_pair in point_pairs:
                for point_name in point_pair:
                    if point_name not in points:
                        points.append(point_name)
        restore_point = config.get("restore_point", "")
        if restore_point and restore_point not in points:
            points.append(restore_point)

        for role in roles:
            if role not in self.ds_dict:
                raise ValueError(f"unknown camera-verified role {role!r}")
            targets = []
            for point_name in points:
                point_rule = self.controller_rules.get(point_name, {})
                if role not in point_rule:
                    raise ValueError(
                        f"camera-verified role {role!r} is missing from {point_name}"
                    )
                targets.append(point_rule[role])
            if any(target != targets[0] for target in targets[1:]):
                raise ValueError(
                    f"camera-verified role {role!r} changes target during the run"
                )

    @staticmethod
    def _less_sensitive_point(point_name: str) -> str:
        prefix = str(point_name).rstrip("0123456789")
        suffix = str(point_name)[len(prefix):]
        if not suffix:
            raise ValueError(f"cannot infer medium point from {point_name!r}")
        point_number = int(suffix)
        if point_number not in (3, 6):
            raise ValueError(
                f"medium mode expects a point ending in 3 or 6, got {point_name!r}"
            )
        return f"{prefix}{point_number - 1}"

    def _adaptive_model_key(self, group_name: str, point_name: str) -> str:
        camera = str(
            (getattr(self, "ds_dict", None) or {}).get(
                "Camera", "unknown-camera"
            )
        ).lower()
        key = "|".join((
            camera,
            str(point_name).strip().lower(),
            str(group_name).strip().lower(),
        ))
        context = getattr(self, "_search_context_id", None)
        if context:
            spec = getattr(self, "_coarse_aperture_specs", {}).get(point_name)
            window = f"|{spec['closed']:.3f}" if spec and getattr(self, "_capture_stage_active", False) else ""
            key += f"|context:{context}{window}"
        return key

    def _hardware_probe_step_limit(self, point_name: str) -> Optional[float]:
        """Return a non-overridable limit for a sensitive optical path."""

        camera = str(
            (getattr(self, "ds_dict", None) or {}).get("Camera", "")
        ).lower()
        point = str(point_name).strip().lower()
        if "cam2" in camera and point == "point6":
            return 0.5
        return None

    def _adaptive_step_limit(
        self,
        group_name: str,
        point_name: str,
        requested_step: float,
        config: Dict,
    ) -> float:
        upper_limit = float(requested_step)
        configured = config.get("point_step_limits", {}).get(
            str(point_name).strip().lower()
        )
        if configured is not None:
            upper_limit = min(upper_limit, float(configured))
        hardware_limit = self._hardware_probe_step_limit(point_name)
        if hardware_limit is not None:
            upper_limit = min(upper_limit, hardware_limit)
        limit = upper_limit
        if config.get("adaptive_learning", True):
            model = getattr(self, "_adaptive_search_model", {}).get(
                self._adaptive_model_key(group_name, point_name), {}
            )
            learned = model.get("safe_step")
            if learned is not None:
                limit = min(limit, float(learned))
        return min(
            upper_limit,
            max(float(config.get("adaptive_min_step", 0.125)), limit),
        )

    def _adaptive_probe_repetitions(
        self, point_name: str, config: Dict
    ) -> int:
        point = str(point_name).strip().lower()
        configured = config.get("point_probe_repetitions", {}).get(point)
        if configured is not None:
            return int(configured)
        # Repetition multiplies the displacement from the round centre. Never
        # do that on an explicitly hardware-limited long-path observation.
        if self._hardware_probe_step_limit(point_name) is not None:
            return 1
        return int(config["probe_repetitions"])

    def _adaptive_direction_order(
        self, group_name: str, point_name: str, actuator_roles
    ):
        directions = [
            (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)
        ]
        if not getattr(self, "_adaptive_search_model", None):
            return directions
        model = self._adaptive_search_model.get(
            self._adaptive_model_key(group_name, point_name), {}
        )
        axes = model.get("axes", {})

        def learned_value(direction):
            axis = 0 if direction[0] else 1
            sign = "positive" if direction[axis] > 0 else "negative"
            statistics = axes.get(str(actuator_roles[axis]), {}).get(sign, {})
            return float(statistics.get("mean_improvement_per_step", 0.0))

        return sorted(directions, key=learned_value, reverse=True)

    @staticmethod
    def _update_running_mean(statistics: Dict, name: str, value: float) -> None:
        count_name = f"{name}_samples"
        count = int(statistics.get(count_name, 0)) + 1
        old_mean = float(statistics.get(name, 0.0))
        statistics[name] = old_mean + (float(value) - old_mean) / count
        statistics[count_name] = count

    def _persist_adaptive_search_model(self) -> None:
        encoded = json.dumps(
            getattr(self, "_adaptive_search_model", {}),
            separators=(",", ":"),
            sort_keys=True,
        )
        try:
            self._persist_alignment_properties({
                "adaptive_search_model_property": encoded,
            })
        except Exception as error:
            warning = getattr(self, "warn_stream", None)
            if warning is not None:
                warning(f"Could not persist adaptive search model: {error}")
        self._push_alignment_value("adaptive_search_model_json", encoded)

    def _learn_from_probe(
        self,
        group_name: str,
        point_name: str,
        actuator_roles,
        previous_position,
        target_position,
        score_before,
        score_after,
        shape_before,
        shape_after,
        visible: bool,
        requested_step: float,
        config: Dict,
        error="",
    ) -> None:
        if not config.get("adaptive_learning", True):
            return
        deltas = [
            float(target) - float(previous)
            for target, previous in zip(target_position, previous_position)
        ]
        displacement = max(abs(delta) for delta in deltas)
        if displacement <= 1.0e-12:
            return

        key = self._adaptive_model_key(group_name, point_name)
        models = getattr(self, "_adaptive_search_model", None)
        if models is None:
            models = {}
            self._adaptive_search_model = models
        model = models.setdefault(key, {
            "camera": str(
                (getattr(self, "ds_dict", None) or {}).get("Camera", "")
            ),
            "point": str(point_name),
            "group": str(group_name),
            "axes": {},
            "successful_probes": 0,
            "failed_visibility_probes": 0,
        })

        hardware_limit = self._hardware_probe_step_limit(point_name)
        configured_limit = config.get("point_step_limits", {}).get(
            str(point_name).strip().lower(), float(requested_step)
        )
        maximum_step = min(float(requested_step), float(configured_limit))
        if hardware_limit is not None:
            maximum_step = min(maximum_step, hardware_limit)
        minimum_step = float(config.get("adaptive_min_step", 0.125))
        safe_step = min(
            maximum_step,
            float(model.get("safe_step", maximum_step)),
        )
        improvement = None
        if score_before is not None and score_after is not None:
            improvement = float(score_before) - float(score_after)

        for role, delta in zip(actuator_roles, deltas):
            if abs(delta) <= 1.0e-12:
                continue
            direction = "positive" if delta > 0 else "negative"
            statistics = model["axes"].setdefault(str(role), {}).setdefault(
                direction,
                {"probes": 0, "visible_probes": 0, "lost_beam_probes": 0},
            )
            statistics["probes"] += 1
            if visible:
                statistics["visible_probes"] += 1
            else:
                statistics["lost_beam_probes"] += 1
            if improvement is not None:
                self._update_running_mean(
                    statistics,
                    "mean_improvement_per_step",
                    improvement / abs(delta),
                )

        if not visible:
            model["failed_visibility_probes"] = int(
                model.get("failed_visibility_probes", 0)
            ) + 1
            safe_step = max(
                minimum_step,
                min(safe_step, displacement)
                * float(config.get("adaptive_backoff", 0.5)),
            )
        else:
            model["successful_probes"] = int(
                model.get("successful_probes", 0)
            ) + 1
            threshold = float(config.get("minimum_improvement_px", 0.1))
            # A visible but worse directional probe is an ordinary optimizer
            # rejection, not evidence that the travel was unsafe. Halving the
            # persistent limit here made cardinal probes collapse every later
            # coarse pass to the minimum step. Only visibility loss backs off;
            # the bounded search already rejects worse optical scores.
            if improvement is not None and improvement >= threshold:
                safe_step = min(
                    maximum_step,
                    max(safe_step, displacement)
                    * float(config.get("adaptive_growth", 1.15)),
                )

        before_centre = (shape_before or {}).get("shape_centroid")
        after_centre = (shape_after or {}).get("shape_centroid")
        model["safe_step"] = min(maximum_step, safe_step)
        model["maximum_step"] = maximum_step
        model["last_probe"] = {
            "recorded_at_utc": self._utc_now(),
            "roles": list(actuator_roles),
            "from": [float(value) for value in previous_position],
            "to": [float(value) for value in target_position],
            "delta": deltas,
            "visible": bool(visible),
            "roundness_error_before": score_before,
            "roundness_error_after": score_after,
            "roundness_improvement": improvement,
            "contour_centre_before": before_centre,
            "contour_centre_after": after_centre,
            "error": str(error),
        }
        self._persist_adaptive_search_model()

    def _move_diagnostic_aperture(self, device, target, config):
        # Match _apply_point's existing full-open acceptance; never loosen
        # mirror or partial-aperture positioning tolerances.
        move_config = config
        if float(target) == 100.0:
            move_config = {**config, "position_tolerance": max(1.0, float(config["position_tolerance"]))}
        self._move_single_axis(device, float(target), move_config)

    def _prepare_capture_interval(self, group_name, point_pair, config, stage_name="capture"):
        """Locate clipping using iris motion only, before allowing mirror probes."""
        point = point_pair[-1]
        role = f"CrimpingDiaphragm{optical_point_group(point)}"
        if role not in self.ds_dict:
            raise ValueError(f"No diagnostic iris is registered for {point}")
        nominal = float(self.controller_rules[point][role])
        for other_role in self.ds_dict:
            if str(other_role).startswith("CrimpingDiaphragm") and other_role != role:
                if float(self.controller_rules[point].get(other_role, -1)) < 99:
                    raise ValueError(f"{point} must park {other_role} fully open for coarse capture")
        if config.get("fast_alignment"):
            # Use the requested point directly. Do not rescan a clipping
            # window before every candidate or motor-step pass.
            self._coarse_aperture_specs[point] = dict(role=role, nominal=nominal,
                closed=nominal, open=50.0, target_reached=True)
            self._aperture_capture_trace[point] = dict(group=group_name, point=point,
                role=role, nominal=nominal, closed=nominal, open=50.0,
                target_reached=True, stage=stage_name, phase="preset", samples=[])
            return
        self._apply_point(point, config)
        device = self._device_for_role(role)
        trace = {"group": group_name, "point": point, "role": role,
                 "nominal": nominal, "stage": stage_name, "samples": [], "phase": "scanning"}
        self._aperture_capture_trace[point] = trace
        last_visible = None

        def observe(value):
            nonlocal last_visible
            self._raise_if_cancelled()
            if config.get("mode") == "source_staged":
                self._assert_learned_context_unchanged(config)
            self._search_progress = {"phase": "finding_aperture_capture", "group": group_name,
                "point": point, "aperture_role": role, "aperture_position": value,
                "message": f"Finding clipping: {role} {value:.3f}% (target {nominal:g}%)"}
            self._move_diagnostic_aperture(device, value, config)
            self._active_point = point
            try:
                centroid = self._measure_point(point, config)
                shape = self._read_beam_shape()
                result = {"visible": True, "area": float(shape["illuminated_pixels"]),
                          "centroid": list(centroid), "roundness_error_pct": float(shape["roundness_error_pct"])}
                last_visible = value
            except LaserNotVisible as error:
                result = {"visible": False, "error": str(error)}
            if config.get("mode") == "source_staged":
                self._assert_learned_context_unchanged(config)
            trace["samples"].append({"position": value, **result})
            return result

        try:
            if config.get("mode") == "source_staged":
                # Slight clipping can disappear as the spot centres, leaving
                # too little contrast to identify the signed residual again.
                window = find_capture_window(nominal, observe, loss_fraction=0.35, drift_px=float("inf"))
            else:
                window = find_capture_window(nominal, observe)
        except Exception as error:
            trace["phase"] = "interrupted"
            # Recover visibility after a failed trial while the search owns motion.
            if last_visible is not None and not self._search_stop.is_set():
                self._move_diagnostic_aperture(device, last_visible, config)
            if isinstance(error, ValueError):
                raise LaserNotVisible(f"{role} capture failed: {error}") from error
            raise
        trace.update({key: value for key, value in window.items() if key != "trace"})
        trace["phase"] = "captured"
        self._coarse_aperture_specs[point] = {**window, "role": role}
        # Different aperture windows produce different scores; a best score
        # from a previous, wider window cannot select today's retained motor.
        self._search_stage_bests.pop((stage_name, group_name), None)

    @staticmethod
    def _coupled_fast_alignment(config):
        return (config.get('fast_alignment', False) and config.get('alignment_objective') == 'centering'
                and config.get('centering_strategy') == 'learned_response')

    def _verify_search_pairs(self, pairs, config):
        verification = []
        source_stage = None
        verified_mirrors = (self._stationary_alignment_mirrors()
                            if self._coupled_fast_alignment(config) else None)
        if config.get("mode") == "source_staged":
            source_stage = self._source_alignment_stages[-1]
            source_stage.update(status="verifying", verification=[])
        for group_name, point_pair in pairs:
            self._raise_if_cancelled()
            point = point_pair[-1]
            if config.get("alignment_objective") == "centering":
                quality = self._verify_centering_pair(point_pair, config)
            else:
                self._measure_aperture_cycle(point_pair, config)
                shape = self._read_beam_shape()
                quality = {"roundness_error_pct": shape["roundness_error_pct"],
                           "contour_centre_drift_px": shape.get("contour_centre_drift_px")}
            spec = self._coarse_aperture_specs.get(point) if self._capture_stage_active else None
            if spec:
                quality.update(capture_target_reached=spec["target_reached"],
                               aperture_closed=spec["closed"], aperture_nominal=spec["nominal"])
            verification.append({"group": group_name, "point": point, **quality})
            if source_stage is not None:
                verification[-1]["diaphragm"] = optical_point_group(point)
                source_stage["verification"] = list(verification)
        if verified_mirrors is not None:
            self._assert_verified_alignment_mirrors(verified_mirrors, config)
            self._verified_mirror_pose = verified_mirrors
        return verification

    def _stationary_alignment_mirrors(self):
        positions = {}
        for index in range(1, len(self.pid_groups)+1):
            _group, roles = self._actuator_group_entry(index)
            for role in roles:
                position, state = self._fresh_position_and_state(self._device_for_role(role))
                if state != 'ON' or not isfinite(position):
                    raise InvalidBeamMeasurement('Paired verification requires stationary ON mirrors')
                positions[role] = position
        return positions

    def _assert_verified_alignment_mirrors(self, expected, config, candidate=None):
        actual = self._stationary_alignment_mirrors()
        tolerance = float(config['position_tolerance'])
        if set(actual) != set(expected) or any(abs(actual[r]-expected[r]) > tolerance for r in expected):
            raise InvalidBeamMeasurement('Mirror pose changed after paired verification')
        if candidate is not None:
            recorded = candidate.get('actuators') or {}
            for role, value in expected.items():
                entry = recorded.get(role) or {}
                if (entry.get('state') != 'ON' or not isfinite(float(entry.get('position', float('nan'))))
                        or abs(float(entry['position'])-value)>tolerance):
                    raise InvalidBeamMeasurement('Reference snapshot does not match verified mirror pose')

    def _aperture_sweep_spec(self, point_pair):
        """Find the one diaphragm changed between an open/closed point pair."""

        rules = getattr(self, "controller_rules", None) or {}
        open_point, closed_point = tuple(point_pair)
        if getattr(self, "_capture_stage_active", False):
            spec = getattr(self, "_coarse_aperture_specs", {}).get(closed_point)
            if spec:
                return spec["role"], spec["closed"], spec["open"]
        open_rule = rules.get(open_point, {})
        closed_rule = rules.get(closed_point, {})
        candidates = []
        for role in set(open_rule).intersection(closed_rule):
            if "diaphragm" not in str(role).lower():
                continue
            if self._is_main_aperture_role(role):
                continue
            try:
                open_value = float(open_rule[role])
                closed_value = float(closed_rule[role])
            except (TypeError, ValueError):
                continue
            if open_value > closed_value:
                candidates.append((role, closed_value, open_value))
        if not candidates:
            return None
        if len(candidates) > 1:
            raise ValueError(
                f"{open_point}/{closed_point} changes more than one diaphragm"
            )
        return candidates[0]

    def _current_response_environment(self, config):
        camera = self.devices[self.ds_dict["Camera"]]
        profile = self._fresh_camera_values(camera, "width", "height", "offsetX", "offsetY",
                                            "exposure_time", "gain", "center_gravity_threshold")
        source = self._fresh_position_and_state(self._device_for_role(config["source_aperture_role"]))[0]
        plates = {role: self._fresh_position_and_state(self._device_for_role(role))[0]
                  for role in self.ds_dict if str(role).lower().startswith("halfwaveplate")}
        return {"camera_device": self.ds_dict["Camera"], "camera_profile": dict(profile),
                "source_device": self.ds_dict[config["source_aperture_role"]],
                "source_position": float(source), "plate_positions": plates}

    def _assert_learned_context_unchanged(self, config):
        baseline = getattr(self, "_learned_context_baseline", None)
        if baseline is None:
            raise InvalidBeamMeasurement("camera/source environment was not captured")
        current = self._current_response_environment(config)
        for key in ("camera_device", "camera_profile", "source_device"):
            if current[key] != baseline[key]:
                raise InvalidBeamMeasurement("camera/source/aperture context changed")
        tolerance = float(config["position_tolerance"])
        if abs(current["source_position"] - baseline["source_position"]) > tolerance:
            raise InvalidBeamMeasurement("source diaphragm changed during response calibration")
        if set(current["plate_positions"]) != set(baseline["plate_positions"]) or any(
            abs(value - baseline["plate_positions"][role]) > tolerance
            for role, value in current["plate_positions"].items()
        ):
            raise InvalidBeamMeasurement("waveplate changed during response calibration")

    def _learned_response_context(self, point_pair):
        specification = self._aperture_sweep_spec(point_pair)
        context = getattr(self, "_search_context_id", None)
        if specification is None or not context:
            raise InvalidBeamMeasurement("a fixed camera/source/aperture context is required")
        role, closed, opened = specification
        return hashlib.sha256(json.dumps({
            "camera_source_context": context, "point": point_pair[-1],
            "role": role, "closed": float(closed),
            "open": float(opened) if getattr(self, "_capture_stage_active", False) else 100.,
        }, sort_keys=True).encode()).hexdigest()[:20]

    def _measure_aperture_cycle(self, point_pair, config: Dict):
        """Measure ring symmetry while opening and repeatedly cycling an iris."""

        target_point = point_pair[-1]
        centering_mode = config.get("alignment_objective") == "centering"
        learned_mode = centering_mode and config.get("centering_strategy") == "learned_response"
        fast_mode = learned_mode and config.get("fast_alignment", False)
        check_pair = centering_mode and config.get("centering_check_aperture_pair", True)
        # Gaussian feedback needs freshly bracketed closed/open/closed images;
        # intermediate legacy shape sweeps add iris travel without information.
        sweep_enabled = config.get("aperture_sweep_enabled", True) and not learned_mode
        if not sweep_enabled and not check_pair:
            centroid = self._measure_point(target_point, config)
            return centroid
        specification = self._aperture_sweep_spec(point_pair)
        if specification is None:
            centroid = self._measure_point(target_point, config)
            return centroid

        role, closed_value, open_value = specification
        if learned_mode and not fast_mode:
            # Absolute screen position changes when the mirror moves. Every
            # candidate therefore gets its own genuinely fully-open reference.
            open_value = 100.
        device = self._device_for_role(role)
        sample_config = {
            **config,
            "samples": int(config["samples"] if centering_mode else config.get("aperture_samples", 1)),
        }
        positions = np.linspace(
            closed_value,
            open_value,
            int(config.get("aperture_sweep_positions", 4)),
        )
        records = []
        current_value = closed_value

        if getattr(self, "_capture_stage_active", False):
            if self._active_point != target_point:
                self._apply_point(target_point, config)
            if not fast_mode:
                self._move_diagnostic_aperture(device, closed_value, config)
            self._active_point = target_point

        def capture(value, phase, cycle=0, move=True):
            nonlocal current_value
            self._raise_if_cancelled()
            if move:
                self._search_progress.update({
                    "phase": "cycling_aperture",
                    "point": target_point,
                    "aperture_role": role,
                    "aperture_position": float(value),
                    "aperture_cycle": int(cycle),
                    "message": (
                        f"{phase}: moving {role} to {float(value):.3f}%"
                    ),
                })
                self._move_diagnostic_aperture(device, float(value), config)
                current_value = float(value)
            centroid = self._measure_point(target_point, sample_config)
            shape = self._read_beam_shape()
            records.append({
                "phase": phase,
                "cycle": int(cycle),
                "aperture_position": float(value),
                "centroid": [float(centroid[0]), float(centroid[1])],
                "shape": shape,
            })
            if learned_mode:
                image = getattr(self, "_last_profile_image", None)
                frame_ids = getattr(self, "_last_profile_frame_ids", [])
                if image is None or not frame_ids:
                    raise InvalidBeamMeasurement("raw aperture images and independent frame identities are required")
                records[-1].update(image=np.array(image, copy=True), frame_ids=list(frame_ids))
                if config.get('shape_metric') == 'elliptical_intensity':
                    records[-1]['raw_frames'] = list(getattr(self,'_last_profile_frames',[]))

        try:
            if not fast_mode:
                capture(closed_value, "Closed reference", move=False)
            if sweep_enabled:
                for index, value in enumerate(positions[1:], start=2):
                    capture(value, f"Opening aperture {index}/{len(positions)}")
                for cycle in range(1, int(config.get("aperture_cycle_count", 2)) + 1):
                    capture(closed_value, "Closing aperture", cycle=cycle)
                    capture(open_value, "Opening aperture", cycle=cycle)
            else:
                capture(open_value, "Open aperture endpoint")
            capture(
                closed_value,
                "Final closed measurement",
                cycle=int(config.get("aperture_cycle_count", 2)),
            )
        finally:
            if not self._search_stop.is_set():
                if abs(float(current_value) - closed_value) > 1.0e-9:
                    self._move_diagnostic_aperture(device, closed_value, config)
                self._active_point = target_point

        centres = np.asarray(
            [record["centroid"] for record in records], dtype=float
        )
        common_centre = np.median(centres, axis=0)
        centre_drift_px = float(np.sqrt(np.mean(np.sum(
            (centres - common_centre) ** 2, axis=1
        ))))
        contour_errors = [
            float(record["shape"]["roundness_error_pct"])
            for record in records
        ]
        contour_error = float(np.median(contour_errors))
        radii = [
            float(record["shape"].get("sigma_major_px", 0.0))
            for record in records
            if float(record["shape"].get("sigma_major_px", 0.0)) > 0
        ]
        reference_radius = float(np.median(radii)) if radii else 1.0
        centre_drift_pct = 100.0 * centre_drift_px / reference_radius
        combined_error = min(
            100.0,
            contour_error
            + float(config.get("aperture_drift_weight", 0.5))
            * centre_drift_pct,
        )
        final_shape = dict(records[-1]["shape"])
        final_shape.update({
            "roundness_error_pct": combined_error,
            "roundness_pct": 100.0 - combined_error,
            "shape_centroid": [
                float(common_centre[0]), float(common_centre[1])
            ],
            "contour_roundness_error_pct": contour_error,
            "aperture_centre_drift_px": centre_drift_px,
            "aperture_centre_drift_pct": centre_drift_pct,
            "aperture_role": role,
            "aperture_closed_position": closed_value,
            "aperture_open_position": open_value,
            "aperture_measurement_count": len(records),
            "aperture_trace": [
                {
                    "phase": record["phase"],
                    "cycle": record["cycle"],
                    "position": record["aperture_position"],
                    "centroid": record["centroid"],
                    "roundness_error_pct": float(
                        record["shape"]["roundness_error_pct"]
                    ),
                }
                for record in records
            ],
        })
        if centering_mode:
            internal = max(finite_nonnegative(r["shape"]["centering_error_px"], "internal centering error") for r in records)
            if not np.isfinite(centres).all():
                raise ValueError("aperture centers must be finite")
            closed_centres = np.asarray([r["centroid"] for r in records
                                        if r["aperture_position"] == closed_value], dtype=float)
            closed_centre = np.median(closed_centres, axis=0)
            aperture_offset = float(np.max(np.linalg.norm(centres - closed_centre, axis=1)))
            final_shape.update({
                "centering_internal_error_px": internal,
                "centering_aperture_error_px": aperture_offset,
                "centering_error_px": max(internal, aperture_offset),
                "alignment_centroid": closed_centre.tolist(),
                "aperture_pair_checked": True,
                "centering_method": "ellipse_centres_and_aperture_endpoints",
            })
            if not learned_mode and open_value > closed_value:
                open_centres = [r["centroid"] for r in records if r["aperture_position"] == open_value]
                if open_centres:
                    final_shape["delta_px"] = (closed_centre - np.median(open_centres, axis=0)).tolist()
        if learned_mode:
            opened = [r for r in records if abs(r["aperture_position"] - open_value) < 1.e-9]
            closed = [r for r in records if abs(r["aperture_position"] - closed_value) < 1.e-9]
            try:
                geometry = aperture_image_residual(
                    [r["image"] for r in opened], [r["image"] for r in closed],
                    float(final_shape.get("contour_floor_threshold", 0.)),
                    width=final_shape.get("preview_width"), height=final_shape.get("preview_height"),
                    centre_model=("gaussian_2d" if config.get("mode") == "source_staged"
                                  else config.get("centre_model", "gaussian_2d")),
                )
            except ApertureGeometryUnavailable as error:
                raise ApertureResidualUnidentified(str(error)) from error
            final_shape.update({
                "residual_px": geometry["residual_px"],
                "centering_error_px": geometry["residual_norm_px"],
                "aperture_geometry_usable": geometry["geometry_usable"],
                "aperture_image_geometry": geometry,
                "response_context": self._learned_response_context(point_pair),
                "measurement_frame_ids": [frame_id for r in records for frame_id in r["frame_ids"]],
                "centering_method": geometry["method"],
            })
            if config.get('shape_metric') == 'elliptical_intensity':
                from DeviceServers.control.laser_pointing.beam_elliptical_symmetry import elliptical_intensity_symmetry
                gaussian = geometry['gaussian_fits']['closed']
                image = np.median(np.stack([r['image'] for r in closed]),axis=0)
                metric = elliptical_intensity_symmetry(image,gaussian_fit=gaussian,
                    threshold=float(final_shape.get('contour_floor_threshold',0.)),
                    width=final_shape.get('preview_width'),height=final_shape.get('preview_height'))
                pulses = [elliptical_intensity_symmetry(frame,gaussian_fit=gaussian,
                    threshold=float(final_shape.get('contour_floor_threshold',0.)),
                    width=final_shape.get('preview_width'),height=final_shape.get('preview_height'))
                          for record in closed for frame in record.get('raw_frames',[])]
                pulse_values = [m['symmetry_error_pct'] for m in pulses if m.get('valid')]
                noise = (1.4826*float(np.median(np.abs(np.asarray(pulse_values)-np.median(pulse_values))))
                         if len(pulse_values)>=3 and len(pulse_values)==len(pulses) else None)
                summary = {key:metric.get(key) for key in ('valid','reason','method','centre',
                    'symmetry_error_pct','opposite_asymmetry_pct','ellipse_axis_ratio_pct','dim_side_xy_pct')}
                if noise is None:
                    summary.update(valid=False,reason='Three valid independent pulse symmetry measurements are required')
                final_shape.update(intensity_symmetry=summary,
                    symmetry_error_pct=metric.get('symmetry_error_pct'),
                    opposite_asymmetry_pct=metric.get('opposite_asymmetry_pct'),
                    symmetry_pulse_scatter_pct=noise,symmetry_noise_measurements=len(pulse_values),
                    symmetry_noise_scope='fixed_median_gaussian_seed',
                    gaussian_open_centre_px=geometry['gaussian_fits']['open']['centre'],
                    gaussian_closed_centre_px=gaussian['centre'])
        self._last_beam_shape = final_shape
        self._search_progress.update({
            "phase": "aperture_cycle_measured",
            "point": target_point,
            "aperture_role": role,
            "delta_px": final_shape.get("delta_px"),
            "aperture_centre_drift_px": centre_drift_px,
            "roundness_error_pct": combined_error,
            "beam_shape": final_shape,
            "message": (
                f"{role} cycle complete: centre drift "
                f"{centre_drift_px:.3f} px, contour error "
                f"{contour_error:.2f}%"
            ),
        })
        return tuple(final_shape["alignment_centroid"] if centering_mode else final_shape["shape_centroid"])

    def _verify_centering_pair(self, point_pair, config):
        measurements = []
        fast_mode = config.get("fast_alignment", False)
        for _ in range(1 if fast_mode else config["measurement_repetitions"]):
            self._raise_if_cancelled()
            if config.get("centering_strategy") == "learned_response":
                self._assert_learned_context_unchanged(config)
            self._measure_aperture_cycle(point_pair, config)
            if config.get("centering_strategy") == "learned_response":
                self._assert_learned_context_unchanged(config)
            shape = dict(self._read_beam_shape())
            if config.get("centering_strategy") == "learned_response" and not shape.get("aperture_geometry_usable"):
                clearance = bool(config.get('_allow_aperture_clearance') and
                                 verified_gaussian_clearance(shape, config['centering_tolerance_px']))
                if not clearance:
                    raise ApertureResidualUnidentified("beam is visible, but aperture clipping is not identifiable during final verification")
                shape['aperture_clearance_passed'] = True
            if (point_pair[0] != point_pair[-1] and config["centering_check_aperture_pair"]
                    and not shape.get("aperture_pair_checked")):
                raise RuntimeError("centering verification requires the open/closed aperture pair")
            measurements.append(shape)
        quality = centering_verification(measurements, config["centering_tolerance_px"],
                                         config["ellipticity_tolerance_pct"],
                                         minimum_repetitions=1 if fast_mode else 3)
        quality["verification_mode"] = "single_open_closed_pair" if fast_mode else "repeated_pairs"
        if fast_mode:
            quality['centering_repeatability']['scatter'] = None
            quality['aperture_clearance_passed'] = any(m.get('aperture_clearance_passed') for m in measurements)
        quality["roundness_error_pct"] = float(np.median([m["roundness_error_pct"] for m in measurements]))
        if config.get("centering_strategy") == "learned_response":
            vectors = np.asarray([m["residual_px"] for m in measurements], dtype=float)
            median = np.median(vectors, axis=0)
            quality.update(residual_px=median.tolist(),
                           residual_noise_px=(None if fast_mode else
                               1.4826 * float(np.median(np.linalg.norm(vectors-median, axis=1)))),
                           measurement_noise_floor_px=config['response_measurement_noise_px'],
                           aperture_geometry=measurements[-1].get("aperture_image_geometry"))
        if config.get('shape_metric') == 'elliptical_intensity':
            last = measurements[-1]
            quality.update(symmetry_valid=bool((last.get('intensity_symmetry') or {}).get('valid')),
                symmetry_error_pct=last.get('symmetry_error_pct'), opposite_asymmetry_pct=last.get('opposite_asymmetry_pct'),
                symmetry_pulse_scatter_pct=last.get('symmetry_pulse_scatter_pct'))
        return quality

    def _optimise_centering_group(self, group_name, point_pair, stage_name, cycle,
                                  motor_step, config, search_origins):
        learned_mode = config.get("centering_strategy") == "learned_response"
        roles = self._actuator_roles_for_group(group_name)
        devices = [self._device_for_role(role) for role in roles]
        start = tuple(self._fresh_position_and_state(d)[0] for d in devices)
        origin = search_origins.setdefault(group_name, start)
        bounds = self._search_bounds(devices, origin, config["radius"])
        target_point = point_pair[-1]
        step = self._adaptive_step_limit(group_name, target_point, float(motor_step), config)
        retained = start
        source_fast = self._coupled_fast_alignment(config)
        coupled_rechecks = []
        shape_main = (config.get('shape_metric') == 'elliptical_intensity'
                      and target_point in ('point2','point3','point5','point6'))
        peer_symmetry_reference = None
        journal = getattr(self, '_alignment_journal', None)
        journal_context = None
        journal_layout = None
        prior_response_samples = []
        shadow_step = step

        def move(position):
            self._raise_if_cancelled()
            readings = [self._fresh_position_and_state(d) for d in devices]
            if any("ON" not in state or "MOVING" in state for _, state in readings):
                raise RuntimeError("centering measurement requires stationary ON actuators")
            current = tuple(value for value, _ in readings)
            if any(abs(a - b) > config["position_tolerance"] for a, b in zip(current, position)):
                self._move_pair(devices, position, config)

        def measure(position):
            if config.get("mode") == "source_staged":
                self._assert_learned_context_unchanged(config)
            move(position)
            if learned_mode:
                self._assert_learned_context_unchanged(config)
            before = [self._fresh_position_and_state(d)[0] for d in devices] if learned_mode else None
            paired_pose = self._stationary_alignment_mirrors() if source_fast else None
            self._search_progress = {"phase": "confirming_centering", "group": group_name,
                                     "point": target_point, "score_metric": "centering_error_px",
                                     "fast_alignment": config.get('fast_alignment', False),
                                     "message": ("Measuring one fresh open/closed pair" if config.get('fast_alignment') else
                                                 "Measuring independent centering repeats; ellipticity is diagnostic")}
            try:
                self._measure_aperture_cycle(point_pair, config)
            except LaserNotVisible as error:
                if learned_mode:
                    raise InvalidBeamMeasurement(str(error)) from error
                raise
            shape = dict(self._read_beam_shape())
            if learned_mode:
                self._assert_learned_context_unchanged(config)
                after = [self._fresh_position_and_state(d) for d in devices]
                if any("ON" not in state or "MOVING" in state for _, state in after):
                    raise InvalidBeamMeasurement("mirror did not remain stationary during image acquisition")
                achieved = [value for value, _state in after]
                if any(abs(a - b) > config["position_tolerance"] for a, b in zip(before, achieved)):
                    raise InvalidBeamMeasurement("mirror position changed during open/closed imaging")
                shape["motor_position_native_units"] = achieved
                if paired_pose is not None:
                    self._assert_verified_alignment_mirrors(paired_pose, config)
                    shape['measured_mirror_pose'] = paired_pose
            if (point_pair[0] != point_pair[-1] and config["centering_check_aperture_pair"]
                    and not shape.get("aperture_pair_checked")):
                raise RuntimeError("centering search requires the open/closed aperture pair")
            return shape

        def observe(record):
            nonlocal retained, journal_context, journal_layout, prior_response_samples, shadow_step
            if record["confirmed"]:
                retained = tuple(record["position"])
            shapes = record["measurements"]
            observation = {
                "index": len(self._search_history) + 1,
                "elapsed_s": monotonic() - self._search_started_at if self._search_started_at else 0.0,
                "group": group_name, "actuator_group": list(self.pid_groups).index(group_name) + 1,
                "stage": stage_name, "cycle": cycle, "motor_step": step,
                "points": list(point_pair), "measured_point": target_point,
                "actuator_position": list(record["position"]),
                "centering_error_px": record["quality"]["median"],
                "ellipticity_error_pct": float(np.median([s["ellipticity_error_pct"] for s in shapes])),
                "roundness_error_pct": float(np.median([s["roundness_error_pct"] for s in shapes])),
                "score_metric": "centering_error_px", "confirmed": record["confirmed"],
                "fast_alignment": config.get('fast_alignment', False),
                "confirmation": {k: v for k, v in record.items() if k not in ("measurements", "position")},
            }
            if learned_mode:
                observation.update(strategy="learned_response", proposal_kind=record.get("proposal_kind"),
                                   residual_px=list(shapes[-1]['residual_px']),
                                   delta_px=list(shapes[-1]['residual_px']),
                                   achieved_displacement=record.get("achieved_displacement"),
                                   prediction=record.get("prediction"),
                                   message=("Learning the local mirror response" if record.get("proposal_kind") == "calibration_probe"
                                            else "Checking a learned correction against fresh open/closed images"))
            else:
                delta = median_aperture_delta(shapes)
                if delta is not None:
                    observation["delta_px"] = delta
            if config.get('shape_metric') == 'elliptical_intensity':
                last = shapes[-1]
                observation.update(symmetry_error_pct=last.get('symmetry_error_pct'),
                    opposite_asymmetry_pct=last.get('opposite_asymmetry_pct'),
                    dim_side_xy_pct=(last.get('intensity_symmetry') or {}).get('dim_side_xy_pct'),
                    gaussian_open_centre_px=last.get('gaussian_open_centre_px'),
                    gaussian_closed_centre_px=last.get('gaussian_closed_centre_px'),
                    symmetry_decision_reason=record.get('decision_reason'),
                    objective_metric=record.get('objective_metric','centering_error_px'))
            self._search_history.append(observation)
            self._search_progress = {**observation, "phase": "centering_confirmed" if record["confirmed"]
                                     else "centering_probe_rejected", "beam_shape": shapes[-1]}

            if journal is None:
                return
            last = shapes[-1]
            frame_ids = [frame for shape in shapes for frame in shape.get('measurement_frame_ids', [])]
            predicted = None
            prediction_input = None
            sample = record.get('calibration_sample')
            comparison = record.get('response_comparison')
            if learned_mode and journal_context is None and last.get('response_context'):
                try:
                    optics = self._capture_alignment_state()['optics']
                    layout = {role: {**optic, 'position': round(optic['position'], 1)}
                              for role, optic in optics.items()}
                    trigger = self._fresh_camera_values(self.devices[self.ds_dict['Camera']],
                        'trigger_mode', 'trigger_delay')
                    journal_context = hashlib.sha256(json.dumps(json_evidence({
                        'response_context': last['response_context'], 'optics': layout,
                        'group': group_name, 'roles': roles, 'camera': self.ds_dict['Camera'], 'trigger': trigger,
                    }), sort_keys=True, allow_nan=False).encode()).hexdigest()
                    journal_layout = {'optics': optics, 'trigger': trigger}
                    prior_response_samples = journal.prior_samples(journal_context, self._search_session_id)
                except Exception as error:
                    predicted = {'status': 'history_unavailable', 'reason': str(error)}
            if journal_context and (record.get('proposal_kind') == 'baseline' or comparison):
                try:
                    prediction_input = dict(position=comparison['start'] if comparison else record['position'],
                        residual_px=record.get('reference_residual_px', last['residual_px']), bounds=bounds,
                        maximum_step=shadow_step, observed_sample=comparison,
                        maximum_condition=config['response_maximum_condition'])
                    predicted = shadow_prediction(prior_response_samples, journal_context, **prediction_input)
                    if predicted.get('executed_move_check', {}).get('historical_response_mismatch'):
                        shadow_step = max(min(step, config['adaptive_min_step']), shadow_step * .5)
                        predicted['next_shadow_step_limit'] = shadow_step
                except Exception as error:
                    predicted = {'status': 'prediction_unavailable', 'reason': str(error)}
            self._write_alignment_journal('response_sample' if sample and journal_context else 'search_step',
                context_id=journal_context or '', sample=sample, shadow=predicted,
                prediction_input=prediction_input, observation=observation, frame_ids=frame_ids,
                reference_frame_ids=record.get('reference_frame_ids'),
                comparison_frame_ids=record.get('comparison_frame_ids'),
                layout=journal_layout, environment=getattr(self, '_learned_context_baseline', None),
                aperture_trace=last.get('aperture_trace'),
                aperture_geometry_usable=last.get('aperture_geometry_usable'),
                symmetry_pulse_scatter_pct=last.get('symmetry_pulse_scatter_pct'))

        def measure_with_journal(position):
            try:
                return measure(position)
            except (SearchCancelled, CenteringSearchCancelled, LearnedSearchCancelled):
                raise
            except Exception as error:
                self._write_alignment_journal('search_measurement_failed', context_id=journal_context or '',
                    stage=stage_name, group=group_name, point=target_point,
                    requested_position=position, error=str(error))
                raise

        def recheck_coupled_plane(record):
            nonlocal peer_symmetry_reference
            if (record.get('proposal_kind') == 'calibration_probe'
                    and np.linalg.norm(record['achieved_displacement']) < min(10., step)):
                # Small probes may finish identifying X/Y before the first
                # learned correction; a full-size accepted probe yields now.
                return True
            # The accepted candidate is already a fresh current-plane pair.
            # Acquire its peer now, before another correction of this mount.
            shape = record['measurements'][-1]
            pose = shape['measured_mirror_pose']
            self._assert_verified_alignment_mirrors(pose, config)
            self._assert_learned_context_unchanged(config)
            pairs = next(pairs for name, pairs in self._point_stages(config) if name == stage_name)
            peer_name, peer_pair = next((name, pair) for name, pair in pairs if name != group_name)
            if peer_pair[-1] not in self._coarse_aperture_specs:
                self._prepare_capture_interval(peer_name, peer_pair, config, stage_name)
            try:
                peer_quality = self._verify_centering_pair(peer_pair, config)
            except ApertureResidualUnidentified as error:
                # Keep provenance: an unidentified peer must not trigger the
                # current mount's low-transmission aperture-widening retry.
                peer_quality = {'centering_passed': False, 'geometry_unidentified': True,
                                'beam_visible': True, 'error': str(error)}
            self._assert_learned_context_unchanged(config)
            self._assert_verified_alignment_mirrors(pose, config)
            peer_spec = self._coarse_aperture_specs.get(peer_pair[-1], {})
            needs_peer = (not peer_quality['centering_passed']
                          or (not config.get('_allow_aperture_clearance', False)
                              and not peer_spec.get('target_reached', True)))
            if shape_main and record.get('objective_metric') == 'symmetry_error_pct':
                if not peer_quality.get('symmetry_valid'):
                    needs_peer = True
                else:
                    current = (float(peer_quality['symmetry_error_pct']),float(peer_quality['symmetry_pulse_scatter_pct']))
                    if peer_symmetry_reference is not None:
                        limit = max(config['symmetry_minimum_improvement_pct'], config['confirmation_noise_multiplier']*
                                    max(current[1],peer_symmetry_reference[1]),1.e-9)
                        needs_peer = needs_peer or current[0] > peer_symmetry_reference[0]+limit
                    if not needs_peer and (peer_symmetry_reference is None or current[0] < peer_symmetry_reference[0]):
                        peer_symmetry_reference = current
            own_quality = {'centering_passed': shape['centering_error_px'] <= config['centering_tolerance_px'],
                           'centering_worst_px': shape['centering_error_px'],
                           'residual_px': list(shape['residual_px']),
                           'symmetry_error_pct': shape.get('symmetry_error_pct'),
                           'opposite_asymmetry_pct': shape.get('opposite_asymmetry_pct'),
                           'verification_mode': 'accepted_candidate_pair',
                           'aperture_clearance_passed': shape.get('aperture_clearance_passed', False)}
            by_group = {group_name: own_quality, peer_name: peer_quality}
            verification = [{'group': name, 'point': pair[-1], **by_group[name]} for name, pair in pairs]
            recheck = {'after_group': group_name, 'proposal_kind': record.get('proposal_kind'),
                       'mirror_pose': dict(pose), 'verification': verification,
                       'yield_to': peer_name if needs_peer else None}
            coupled_rechecks.append(recheck)
            self._search_progress = {'phase': 'coupled_plane_rechecked', **recheck,
                'message': (f'Switching to {peer_name}: fresh peer check is outside tolerance'
                            if needs_peer else 'Both planes rechecked after the accepted correction')}
            stages = getattr(self, '_source_alignment_stages', [])
            if stages:
                stages[-1].setdefault('coupled_rechecks', []).append(recheck)
            self._record_alignment_event('coupled_plane_rechecked', **recheck)
            self._write_alignment_journal('peer_rechecked', context_id=journal_context or '', **recheck)
            return not needs_peer

        parameters = SearchParameters(
            initial_step=step, minimum_step=step, step_schedule=(step,),
            tolerance_px=config["centering_tolerance_px"], max_evaluations=config["max_evaluations"],
            minimum_improvement_px=config["centering_minimum_improvement_px"],
            probe_repetitions=self._adaptive_probe_repetitions(target_point, config),
        )
        try:
            if learned_mode:
                def retain_known_position(position):
                    if not self._search_stop.is_set() and not getattr(self, "_unconfirmed_axis_stop", None):
                        move(position)

                search = symmetry_refinement_search if shape_main else learned_response_search
                extra = {'minimum_improvement_pct':config['symmetry_minimum_improvement_pct']} if shape_main else {}
                result, evidence = search(
                    measure_with_journal, retain_known_position, start, bounds,
                    ResponseParameters(
                        probe_step=min(step, config["response_probe_step"]),
                        minimum_probe_step=min(step, config["adaptive_min_step"]), maximum_step=step,
                        tolerance_px=config["centering_tolerance_px"],
                        minimum_improvement_px=config["centering_minimum_improvement_px"],
                        noise_multiplier=config["confirmation_noise_multiplier"],
                        repetitions=config["measurement_repetitions"], max_evaluations=config["max_evaluations"],
                        maximum_condition=config["response_maximum_condition"], position_tolerance=config["position_tolerance"],
                        fast_mode=config.get("fast_alignment", False),
                        measurement_noise_px=config["response_measurement_noise_px"],
                        allow_clearance=config.get("_allow_aperture_clearance", False),
                    ),
                    context_id=self._learned_response_context(point_pair),
                    cancelled=self._search_stop.is_set, on_observation=observe,
                    step_limit=lambda: self._adaptive_step_limit(group_name, target_point, float(motor_step), config),
                    after_improvement=recheck_coupled_plane if source_fast else None,
                    **extra,
                )
                models = getattr(self, "_learned_response_models", None)
                if models is None:
                    models = self._learned_response_models = {}
                # Diagnostic memory only. Each future run must first acquire
                # two fresh independent motor directions before predicting.
                models[evidence["context_id"]] = evidence["response_model"]
            else:
                result, evidence = confirmed_centering_search(
                    measure_with_journal, move, start, bounds, parameters,
                    repetitions=config["measurement_repetitions"],
                    noise_multiplier=config["confirmation_noise_multiplier"],
                    cancelled=self._search_stop.is_set, on_observation=observe,
                    step_limit=lambda: self._adaptive_step_limit(group_name, target_point, float(motor_step), config),
                )
        except (SearchCancelled, CenteringSearchCancelled, LearnedSearchCancelled):
            raise SearchCancelled()
        except ApertureResidualUnidentified:
            if shape_main:
                raise
            move(retained)
            # A very tight preset can leave too little transmitted light for
            # a usable Gaussian displacement. Widen only that iris, then start
            # a new response context; never reuse the old aperture's model.
            shape = self._read_beam_shape()
            geometry = shape.get('aperture_image_geometry') or {}
            retry = int(config.get('_fast_aperture_retries', 0))
            spec = getattr(self, '_coarse_aperture_specs', {}).get(target_point)
            if (config.get('fast_alignment') and retry < 2 and spec
                    and geometry.get('reason') == 'insufficient_transmission'):
                old_closed = float(spec['closed'])
                widened = min(float(spec['open']) * .9, max(old_closed+2., old_closed*1.5))
                if widened > old_closed:
                    spec.update(closed=widened, target_reached=False)
                    self._aperture_capture_trace.get(target_point, {}).update(
                        closed=widened, target_reached=False, phase='widened_for_signal')
                    self._search_stage_bests.pop((stage_name, group_name), None)
                    result = self._optimise_centering_group(group_name, point_pair, stage_name,
                        cycle, motor_step, {**config, '_fast_aperture_retries': retry+1}, search_origins)
                    result['aperture_retry_count'] = retry+1
                    return result
            raise
        except InvalidBeamMeasurement as error:
            if shape_main:
                raise
            move(retained)
            raise LaserNotVisible(f"learned response measurement is unavailable: {error}") from error
        except AxisStopUnconfirmed:
            raise
        except Exception:
            if shape_main:
                raise
            move(retained)
            raise
        quality = centering_verification(evidence["measurements"], config["centering_tolerance_px"],
                                         config["ellipticity_tolerance_pct"],
                                         minimum_repetitions=1 if config.get("fast_alignment") else 3)
        if config.get("fast_alignment"):
            quality['centering_repeatability']['scatter'] = None
            quality['verification_mode'] = 'single_open_closed_pair'
        result_record = {"group": group_name, "stage": stage_name, "cycle": cycle,
                "points": list(point_pair), "start_position": list(start),
                "best_position": list(result.best_position), "search_origin": list(origin),
                "best_centering_error_px": result.best_score, "score_metric": "centering_error_px",
                "evaluations": result.evaluations, "reason": result.reason,
                "measurement_count": evidence["measurement_count"], "quality": quality}
        if learned_mode:
            result_record.update(strategy="learned_response", response_model=evidence["response_model"],
                                 local_recalibrations=evidence["local_recalibrations"])
        if coupled_rechecks:
            result_record['coupled_rechecks'] = coupled_rechecks
        if shape_main:
            result_record.update(score_metric='symmetry_error_pct',best_symmetry_error_pct=result.best_score,
                best_centering_error_px=evidence['measurements'][-1]['centering_error_px'],
                symmetry_status=evidence['symmetry_status'],tested_step_native=evidence['tested_step_native'])
        return result_record

    def _optimise_group(
        self,
        group_name: str,
        point_pair: Tuple[str, str],
        stage_name: str,
        cycle: int,
        motor_step: float,
        config: Dict,
        search_origins: Dict,
    ) -> Dict:
        if config.get("alignment_objective") == "centering":
            return self._optimise_centering_group(group_name, point_pair, stage_name, cycle,
                                                  motor_step, config, search_origins)
        actuator_roles = self._actuator_roles_for_group(group_name)
        actuator_devices = [self._device_for_role(role) for role in actuator_roles]
        start = tuple(
            self._fresh_position_and_state(device)[0]
            for device in actuator_devices
        )
        origin = search_origins.setdefault(group_name, start)
        bounds = self._search_bounds(actuator_devices, origin, config["radius"])
        target_point = point_pair[-1]
        requested_motor_step = float(motor_step)
        motor_step = self._adaptive_step_limit(
            group_name, target_point, requested_motor_step, config
        )
        parameters = SearchParameters(
            initial_step=motor_step,
            minimum_step=motor_step,
            tolerance_px=config["roundness_tolerance_pct"],
            max_evaluations=config["max_evaluations"],
            minimum_improvement_px=config["minimum_improvement_px"],
            step_schedule=(motor_step,),
            probe_repetitions=self._adaptive_probe_repetitions(
                target_point, config
            ),
            unchanged_response_tolerance_px=config[
                "unchanged_response_tolerance_px"
            ],
            plateau_evaluations=int(config.get(
                "group_plateau_probe_limit", 5
            )),
            plateau_min_improvement=float(config.get(
                "group_plateau_min_improvement_pct", 5.0
            )),
        )
        last_optical_signature = ()
        best_visible_position = start
        best_visible_score = float("inf")
        best_visible_shape = None
        baseline_centre = None
        baseline_shape = None

        def objective(position):
            nonlocal last_optical_signature, best_visible_position
            nonlocal best_visible_score, best_visible_shape
            nonlocal baseline_centre, baseline_shape
            self._raise_if_cancelled()
            previous_position = tuple(
                self._fresh_position_and_state(device)[0]
                for device in actuator_devices
            )
            move_delta = [
                float(target) - float(current)
                for target, current in zip(position, previous_position)
            ]
            last_beam_shape = getattr(self, "_search_progress", {}).get("beam_shape")
            self._search_progress = {
                "phase": "moving_actuators",
                "cycle": cycle,
                "stage": stage_name,
                "group": group_name,
                "motor_step": motor_step,
                "requested_motor_step": requested_motor_step,
                "points": list(point_pair),
                "measured_point": target_point,
                "actuator_roles": list(actuator_roles),
                "previous_actuator_position": list(previous_position),
                "actuator_position": list(position),
                "move_delta": move_delta,
                "message": (
                    f"Moving {group_name}: "
                    + ", ".join(
                        f"{role} to {target:.3f} ({delta:+.3f})"
                        for role, target, delta in zip(
                            actuator_roles, position, move_delta
                        )
                    )
                ),
            }
            if last_beam_shape:
                self._search_progress["beam_shape"] = last_beam_shape
            self._move_pair(actuator_devices, position, config)
            try:
                test = self._measure_aperture_cycle(point_pair, config)
                test_shape = self._read_beam_shape()
            except LaserNotVisible as error:
                # The baseline must be visible, but a directional probe is
                # allowed to leave the usable camera/beam path. Score that
                # candidate as rejected, restore the last measured-good
                # position, and let the bounded search try another direction.
                if baseline_centre is None:
                    raise
                self._learn_from_probe(
                    group_name,
                    target_point,
                    actuator_roles,
                    previous_position,
                    position,
                    best_visible_score if np.isfinite(best_visible_score) else None,
                    None,
                    best_visible_shape,
                    None,
                    False,
                    requested_motor_step,
                    config,
                    error=error,
                )
                last_optical_signature = (
                    1.0e9,
                    *tuple(float(value) for value in position),
                )
                elapsed_s = (
                    monotonic() - self._search_started_at
                    if self._search_started_at is not None
                    else 0.0
                )
                next_maximum_step = self._adaptive_step_limit(
                    group_name, target_point, requested_motor_step, config
                )
                observation = {
                    "index": len(self._search_history) + 1,
                    "elapsed_s": elapsed_s,
                    "group": group_name,
                    "stage": stage_name,
                    "motor_step": motor_step,
                    "requested_motor_step": requested_motor_step,
                    "points": list(point_pair),
                    "measured_point": target_point,
                    "actuator_position": list(position),
                    "roundness_error_pct": 100.0,
                    "score_metric": "contour_symmetry_error_pct",
                    "error_px": 100.0,
                    "message": (
                        "Beam disappeared; rejecting probe and returning to "
                        f"{best_visible_position}. Next maximum step: "
                        f"{next_maximum_step:.3f}"
                    ),
                }
                self._search_history.append(observation)
                self._write_alignment_journal('search_measurement_failed', stage=stage_name, group=group_name,
                    point=target_point, requested_position=position, error=str(error))
                self._search_progress = {
                    **observation,
                    "phase": "probe_rejected",
                    "observation_index": observation["index"],
                }
                if tuple(position) != best_visible_position:
                    self._search_progress.update({
                        "phase": "restoring_last_visible_position",
                        "message": observation["message"],
                    })
                    self._move_pair(
                        actuator_devices, best_visible_position, config
                    )
                return 100.0
            if baseline_centre is None:
                baseline_centre = test
                baseline_shape = test_shape
            reference = baseline_centre
            reference_shape = baseline_shape
            delta_x = reference[0] - test[0]
            delta_y = reference[1] - test[1]
            # Each threshold's border is fitted independently. A good beam
            # has circular borders with coincident centres at all heights.
            # Absolute camera position and baseline displacement are only
            # diagnostics, never part of the actuator objective.
            score = test_shape["roundness_error_pct"]
            self._learn_from_probe(
                group_name,
                target_point,
                actuator_roles,
                previous_position,
                position,
                best_visible_score if np.isfinite(best_visible_score) else None,
                score,
                best_visible_shape,
                test_shape,
                True,
                requested_motor_step,
                config,
            )
            self.previos_pos = {"X": reference[0], "Y": reference[1]}
            self.current_pos = {"X": test[0], "Y": test[1]}
            self.deltas = [delta_x, delta_y]
            last_optical_signature = (
                test[0],
                test[1],
                test_shape["roundness_pct"],
                test_shape.get("contour_centre_drift_px", 0.0),
            )
            improved = (
                score < best_visible_score - config["minimum_improvement_px"]
            )
            if improved:
                best_visible_score = score
                best_visible_position = tuple(position)
                best_visible_shape = test_shape
            self._search_progress = {
                "phase": "measuring",
                "cycle": cycle,
                "stage": stage_name,
                "group": group_name,
                "motor_step": motor_step,
                "requested_motor_step": requested_motor_step,
                "points": list(point_pair),
                "measured_point": target_point,
                "actuator_position": list(position),
                "reference_centroid": list(reference),
                "test_centroid": list(test),
                "delta_px": [delta_x, delta_y],
                "reference_roundness_pct": reference_shape["roundness_pct"],
                "test_roundness_pct": test_shape["roundness_pct"],
                "roundness_error_pct": score,
                "beam_shape": test_shape,
                "score_metric": "contour_symmetry_error_pct",
                # Compatibility for older clients; this value is a percent,
                # not a centroid distance.
                "error_px": score,
            }
            group_index = list(self.pid_groups).index(group_name) + 1
            elapsed_s = (
                monotonic() - self._search_started_at
                if self._search_started_at is not None
                else 0.0
            )
            observation = {
                "index": len(self._search_history) + 1,
                "elapsed_s": elapsed_s,
                "diaphragm": group_index,
                "actuator_group": group_index,
                "group": group_name,
                "stage": stage_name,
                "motor_step": motor_step,
                "requested_motor_step": requested_motor_step,
                "points": list(point_pair),
                "measured_point": target_point,
                "actuator_position": list(position),
                "delta_px": [delta_x, delta_y],
                "reference_roundness_pct": reference_shape["roundness_pct"],
                "test_roundness_pct": test_shape["roundness_pct"],
                "roundness_error_pct": score,
                "score_metric": "contour_symmetry_error_pct",
                "error_px": score,
            }
            self._search_history.append(observation)
            self._write_alignment_journal('search_step', observation={**observation, 'confirmed': bool(improved)},
                aperture_trace=test_shape.get('aperture_trace'))
            self._search_progress["observation_index"] = observation["index"]
            if not improved and tuple(position) != best_visible_position:
                # Return every rejected probe to the last measured-good
                # actuator position before trying another direction.
                self._raise_if_cancelled()
                self._move_pair(actuator_devices, best_visible_position, config)
            return score

        try:
            result = bounded_pattern_search(
                objective,
                start=start,
                bounds=bounds,
                parameters=parameters,
                cancelled=self._search_stop.is_set,
                response_signature=lambda: last_optical_signature,
                step_limit=lambda: self._adaptive_step_limit(
                    group_name, target_point, requested_motor_step, config
                ),
                direction_order=self._adaptive_direction_order(
                    group_name, target_point, actuator_roles
                ),
            )
        except (SearchCancelled, AxisStopUnconfirmed):
            raise
        except Exception as search_error:
            # A probe can move the spot outside the usable optical path. Never
            # leave the mount at that failed candidate: return to the best
            # position for which both point centroids and the beam shape were
            # actually visible.
            try:
                self._move_pair(actuator_devices, best_visible_position, config)
            except Exception as restore_error:
                raise RuntimeError(
                    f"automatic probe failed ({search_error}); could not restore "
                    f"last visible position {best_visible_position}: {restore_error}"
                ) from search_error
            raise
        if result.reason == "cancelled":
            raise SearchCancelled()

        retained_position = tuple(result.best_position)
        retained_score = float(result.best_score)
        stage_bests = getattr(self, "_search_stage_bests", None)
        if stage_bests is not None:
            best_key = (stage_name, group_name)
            previous_best = stage_bests.get(best_key)
            if previous_best is None or retained_score < previous_best["score"]:
                stage_bests[best_key] = {
                    "position": retained_position,
                    "score": retained_score,
                }
            else:
                retained_position = tuple(previous_best["position"])
                retained_score = float(previous_best["score"])
        self._move_pair(actuator_devices, retained_position, config)

        return {
            "cycle": cycle,
            "stage": stage_name,
            "group": group_name,
            "motor_step": motor_step,
            "requested_motor_step": requested_motor_step,
            "points": list(point_pair),
            "start_position": list(start),
            "search_origin": list(origin),
            "best_position": list(retained_position),
            "best_roundness_error_pct": retained_score,
            "best_error_px": retained_score,
            "evaluations": result.evaluations,
            "reason": result.reason,
        }

    def _actuator_roles_for_group(self, group_name: str) -> Tuple[str, str]:
        group_names = list(self.pid_groups)
        if group_name not in group_names:
            raise ValueError(f"unknown PID group {group_name!r}")
        actuator_groups = [
            roles
            for name, roles in self.groups.items()
            if str(name).lower().startswith("actuators")
        ]
        index = group_names.index(group_name)
        if index >= len(actuator_groups):
            raise ValueError(f"no actuator group corresponds to {group_name!r}")
        roles = actuator_groups[index]
        if isinstance(roles, str) or len(roles) != 2:
            raise ValueError(f"actuator group for {group_name!r} must contain X and Y")
        return tuple(roles)

    def _actuator_group_entry(self, group_index: int) -> Tuple[str, Tuple[str, str]]:
        actuator_groups = [
            (str(name), roles)
            for name, roles in self.groups.items()
            if str(name).lower().startswith("actuators")
        ]
        if group_index < 1 or group_index > len(actuator_groups):
            raise ValueError(f"actuator group {group_index} is not configured")
        group_name, roles = actuator_groups[group_index - 1]
        if isinstance(roles, str) or len(roles) != 2:
            raise ValueError(f"{group_name} must contain X and Y actuator roles")
        return group_name, tuple(roles)

    def _device_for_role(self, role: str):
        device_name = self.ds_dict[role]
        if isinstance(device_name, tuple):
            device_name = device_name[0]
        if device_name not in self.devices:
            self.devices[device_name] = Device(device_name)
        return self.devices[device_name]

    @staticmethod
    def _actuator_lifecycle(device) -> Dict:
        def value(name, default=""):
            try:
                proxy = device.getDeviceProxy()
                return str(proxy.read_attribute(name).value).strip().upper()
            except Exception:
                try:
                    return str(getattr(device, name)).strip().upper()
                except Exception:
                    return default

        try:
            state = str(device.getDeviceProxy().state()).strip().upper()
        except Exception:
            state = value("state", "UNKNOWN")
        state_name = state.rsplit(".", 1)[-1]
        connection = value("hardware_connection_state")
        initialization = value("initialization_state")
        detail = value("hardware_lifecycle_status")
        disconnected = connection in {
            "DISCONNECTED",
            "POWER_OFF",
            "POWER_STATUS_UNAVAILABLE",
        } or state_name in {"FAULT", "OFF", "UNKNOWN", "UNREACHABLE"}
        ready = not disconnected and (
            initialization == "SUCCEEDED"
            or connection == "READY"
            or state_name in {"ON", "MOVING", "RUNNING"}
        )
        return {
            "state": state,
            "connection": connection,
            "initialization": initialization,
            "detail": detail,
            "ready": ready,
        }

    @staticmethod
    def _search_bounds(devices, start: Sequence[float], radius: float):
        bounds = []
        for device, centre in zip(devices, start):
            lower = centre - radius
            upper = centre + radius
            limits = None
            try:
                important = list(device.important_parameters)
                limits = float(important[0]), float(important[1])
                if not all(np.isfinite(limits)) or limits[0] > limits[1]:
                    limits = None
            except Exception:
                pass
            if limits is None:
                try:
                    attribute = device.get_attribute_config("position")
                    limits = float(attribute.min_value), float(attribute.max_value)
                    if not all(np.isfinite(limits)) or limits[0] > limits[1]:
                        limits = None
                except Exception:
                    pass
            if limits is None:
                raise ValueError("actuator limits are unavailable; automatic movement is blocked")
            if not limits[0] <= centre <= limits[1]:
                raise ValueError("current actuator position is outside its limits")
            lower, upper = max(lower, limits[0]), min(upper, limits[1])
            bounds.append((lower, upper))
        return bounds

    @staticmethod
    def _command_error(result):
        if result is None:
            return ""
        if isinstance(result, bool):
            return "" if result else "command returned False"
        if isinstance(result, (int, float)):
            return "" if float(result) == 0.0 else str(result)
        text = str(result).strip()
        return "" if text in ("", "0", "0.0") else text

    @staticmethod
    def _is_command_timeout(error) -> bool:
        normalized = str(error).lower().replace("_", "")
        return "timeout" in normalized or "timedout" in normalized

    def _move_pair(self, devices, positions, config):
        errors = []

        def move(device, position):
            try:
                self._move_single_axis(device, float(position), config)
            except Exception as error:
                errors.append(error)

        threads = [
            Thread(target=move, args=(device, position), daemon=True)
            for device, position in zip(devices, positions)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if errors:
            if any(isinstance(error, SearchCancelled) for error in errors):
                raise SearchCancelled()
            raise RuntimeError(
                "actuator movement failed: "
                + "; ".join(str(error) for error in errors)
            )

    def _move_single_axis(self, device, target: float, config):
        self._raise_if_cancelled()
        if self._calibrate_full_open_endpoint(device, target, config):
            return
        endpoint_required = (float(target) == 100.0
                             and self._full_open_endpoint_definition(
                                 device, working=config.get("_working_point", False)
                             ) is not None)
        command_timed_out = False
        try:
            result = device.move_axis_abs(float(target))
        except Exception as error:
            # Standa commands block until the physical move and final hardware
            # readback complete. A move longer than the Tango client's short
            # request timeout can therefore keep running successfully on the
            # server. Treat only that timeout as an unknown result and prove
            # completion from direct position/state reads below.
            if not self._is_command_timeout(error):
                raise
            command_timed_out = True
        else:
            command_error = self._command_error(result)
            if command_error:
                raise RuntimeError(command_error)

        # DS_Standa_Motor.move_axis_abs blocks on command_wait_for_stop and then
        # performs a hardware get_position read. Verify the published result as
        # well, allowing for the configured motor conversion/rounding.
        deadline = monotonic() + config["motion_timeout_s"]
        last_actual = None
        while monotonic() < deadline:
            self._raise_if_cancelled()
            try:
                last_actual, state = self._fresh_position_and_state(device)
            except Exception as error:
                if command_timed_out and self._is_command_timeout(error):
                    self._interruptible_sleep(config["motion_poll_s"])
                    continue
                raise RuntimeError(f"could not read motor position/state: {error}")
            if (
                abs(last_actual - target) <= config["position_tolerance"]
                and "MOVING" not in state
            ):
                if endpoint_required and not self._calibrate_full_open_endpoint(device, target, config):
                    raise RuntimeError("Configured full-open endpoint is not confirmed")
                return
            # Mono-axis move_axis_abs returns only after the child command has
            # stopped.  Waiting for the full automatic-search timeout after a
            # stopped readback mismatch hides the real failure and blocks the
            # controller's Tango monitor for minutes.
            if "MOVING" not in state:
                if endpoint_required and self._calibrate_full_open_endpoint(device, target, config):
                    return
                raise RuntimeError(
                    f"motor stopped at {last_actual}, expected {target}"
                )
            self._interruptible_sleep(config["motion_poll_s"])
        raise RuntimeError(
            f"motor did not reach {target} within {config['motion_timeout_s']} s; "
            f"last readback was {last_actual}"
        )

    def _full_open_endpoint_definition(self, device, *, working=False):
        definitions = json.loads(getattr(self, 'full_open_endpoint_calibrations', '{}') or '{}')
        if not isinstance(definitions, dict):
            raise ValueError('full_open_endpoint_calibrations must be a JSON object')
        if working:
            # These V0 irises use the RIGHT limit switch at full opening.
            # The same physical iris has different roles in Cam1 and Cam2.
            full_open_devices = {
                "elyse/motorized_devices/de1", "manip/v0/dv01",
                "manip/v0/dv02", "manip/v0/dv03",
            }
            for role, name in getattr(self, "ds_dict", {}).items():
                if isinstance(name, str) and name.lower() in full_open_devices:
                    definitions.setdefault(role, {"endpoint": "RIGHT"})
        for role, definition in definitions.items():
            if 'diaphragm' not in str(role).lower() or role not in self.ds_dict:
                continue
            if self._device_for_role(role) is not device:
                continue
            if not isinstance(definition, dict) or definition.get('endpoint') not in ('RIGHT','LEFT'):
                raise ValueError(f'Invalid full-open endpoint definition for {role}')
            nominal = float(definition.get('position', 100.))
            window = float(definition.get('max_counter_error', 5.))
            if nominal != 100. or not isfinite(window) or not 0 < window <= 5.:
                raise ValueError(f'Invalid full-open counter calibration window for {role}')
            return {'role': role, 'position': nominal, 'endpoint': definition['endpoint'],
                    'max_counter_error': window}
        return None

    @staticmethod
    def _fresh_endpoint_state(device):
        # Standa updates its endpoint attribute from the native status sample.
        # Refresh that sample before bypassing the Taurus polling cache.
        result = device.get_controller_status()
        error = DS_LaserPointing._command_error(result)
        if error:
            raise RuntimeError(f'Could not refresh physical endpoint: {error}')
        try:
            proxy = device.getDeviceProxy()
        except AttributeError:
            return str(device.endpoint_state).upper()
        original = proxy.get_source()
        direct = getattr(type(original), 'DEV', None)
        if direct is None:
            raise RuntimeError('Endpoint proxy does not expose a direct-read source')
        try:
            proxy.set_source(direct)
            return str(proxy.read_attribute('endpoint_state').value).upper()
        finally:
            proxy.set_source(original)

    def _calibrate_full_open_endpoint(self, device, target, config):
        if float(target) != 100.:
            return False
        definition = self._full_open_endpoint_definition(
            device, working=config.get("_working_point", False)
        )
        if definition is None:
            return False
        actual, state = self._fresh_position_and_state(device)
        if state != 'ON':
            return False
        endpoint = self._fresh_endpoint_state(device)
        actual, state = self._fresh_position_and_state(device)
        if state != 'ON' or endpoint != definition['endpoint']:
            return False
        nominal = definition['position']
        if not isfinite(actual) or abs(actual-nominal) > definition['max_counter_error']:
            raise RuntimeError(f"Full-open endpoint counter {actual} is outside its calibration window")
        if actual != nominal:
            self._raise_if_cancelled()
            result = device.define_position(nominal)  # Counter definition only; no movement/homing.
            error = self._command_error(result)
            if error:
                raise RuntimeError(f'Full-open counter definition failed: {error}')
            after, after_state = self._fresh_position_and_state(device)
            if (after_state != 'ON' or abs(after-nominal) > .01
                    or self._fresh_endpoint_state(device) != endpoint):
                raise RuntimeError('Full-open counter definition could not be verified')
            record = dict(role=definition['role'], endpoint=endpoint,
                          raw_position_before=actual, position_after=after,
                          physical_motion_commanded=False)
            self._search_progress['full_open_endpoint_calibration'] = record
            automatic = self._search_is_running()
            self._record_alignment_event(
                'full_open_endpoint_calibrated',
                source="automatic" if automatic else "manual",
                session_id=self._search_session_id if automatic else str(uuid4()),
                **record,
            )
        return True

    @staticmethod
    def _fresh_position_and_state(device) -> Tuple[float, str]:
        """Read hardware-backed values instead of Taurus' polling cache."""

        try:
            proxy = device.getDeviceProxy()
        except AttributeError:
            return float(device.position), str(device.state).upper()

        original_source = proxy.get_source()
        direct_source = getattr(type(original_source), "DEV", None)
        if direct_source is None:
            raise RuntimeError("device proxy does not expose a direct-read source")
        try:
            proxy.set_source(direct_source)
            position = float(proxy.read_attribute("position").value)
            state = str(proxy.state()).upper()
        finally:
            proxy.set_source(original_source)
        return position, state

    def _move_multi_axis(self, device, value, config):
        self._raise_if_cancelled()
        self._require_confirmed_axis_stop()
        axis = int(value[0])
        target = float(value[1])
        # Multi-axis OWIS servers expose move_axis as a DevVarDoubleArray.
        # The historical move_axis_abs alias used to be declared as a scalar
        # command and could not transport [axis, target] through Tango.
        try:
            result = device.move_axis([float(axis), target])
        except Exception as error:
            # A Tango request timeout is an unknown command result: the OWIS
            # server can keep executing the accepted move. Prove completion
            # from subsequent position/state reads instead of issuing the
            # command a second time while the stage may already be moving.
            if not self._is_command_timeout(error):
                raise
        else:
            command_error = self._command_error(result)
            if command_error and not self._is_command_timeout(command_error):
                raise RuntimeError(command_error)

        try:
            self._wait_for_axis_target(device, axis, target, config)
        except Exception:
            # The move has been submitted. Finish stopping this axis before
            # releasing the preset/search worker or starting a restore.
            self._stop_and_verify_axis(device, axis)
            raise

    def _wait_for_axis_target(self, device, axis, target, config):
        deadline = monotonic() + config["motion_timeout_s"]
        stable = 0
        last_actual = None
        last_read_error = ""
        while monotonic() < deadline:
            self._raise_if_cancelled()
            try:
                state = device.get_status_axis(axis)
                last_actual = float(device.read_position_axis(axis))
            except Exception as error:
                # The OWIS aggregator may be serialization-busy for longer
                # than the client's 3 s timeout while a long axis move is in
                # progress. Retry only timeouts; other errors remain fatal.
                if self._is_command_timeout(error):
                    last_read_error = str(error)
                    self._interruptible_sleep(config["motion_poll_s"])
                    continue
                raise RuntimeError(
                    f"could not read OWIS axis {axis} position/state: {error}"
                )
            moving = self._state_is_moving(state)
            if (
                not moving
                and abs(last_actual - target) <= config["position_tolerance"]
            ):
                stable += 1
                if stable >= config["position_stable_reads"]:
                    return
            else:
                stable = 0
            self._interruptible_sleep(config["motion_poll_s"])
        raise RuntimeError(
            f"OWIS axis {axis} did not reach {target} within "
            f"{config['motion_timeout_s']} s; last readback was {last_actual}; "
            f"last transient read error was {last_read_error or 'none'}"
        )

    def _stop_and_verify_axis(self, device, axis):
        self._unconfirmed_axis_stop = (device, axis)
        try:
            command_error = self._command_error(device.stop_axis(axis))
            if command_error:
                raise RuntimeError(command_error)

            # PS90 can report ON during motion. Require fresh, stable positions
            # after the acknowledged stop, even when the status is already ON.
            previous = None
            stable = 0
            deadline = monotonic() + 3.0
            while monotonic() < deadline:
                state = device.get_status_axis(axis)
                position = float(device.read_position_axis(axis))
                if (state in (DevState.ON, DevState.STANDBY, DevState.OFF)
                        and isfinite(position) and previous is not None
                        and abs(position - previous) <= 0.002):
                    stable += 1
                    if stable >= 2:
                        self._unconfirmed_axis_stop = None
                        return
                else:
                    stable = 0
                previous = position
                sleep(0.2)
            raise RuntimeError("position did not settle after Stop")
        except Exception as error:
            raise AxisStopUnconfirmed(
                f"OWIS axis {axis} stop could not be confirmed: {error}"
            ) from error

    def _require_confirmed_axis_stop(self):
        if getattr(self, "_unconfirmed_axis_stop", None):
            raise AxisStopUnconfirmed("Confirm the OWIS stop before starting another optical move")

    def _publish_axis_stop_error(self, error):
        self._active_point = ""
        self._search_status = "axis stop unconfirmed"
        self._search_progress = {
            "phase": "axis_stop_unconfirmed", "message": str(error),
        }
        self._actuator_initialization_status = {
            "phase": "axis_stop_unconfirmed", "group": 0, "message": str(error),
        }
        self.error(str(error))

    def _retry_axis_stop(self):
        try:
            self._stop_and_verify_axis(*self._unconfirmed_axis_stop)
        except AxisStopUnconfirmed as error:
            self._publish_axis_stop_error(error)
        else:
            self._search_status = "cancelled; current alignment kept"
            self._search_progress = {
                "phase": "cancelled_keep_current", "message": "OWIS axis stopped",
            }
            self._actuator_initialization_status = {
                "phase": "point_application_cancelled", "group": 0,
                "message": "OWIS axis stopped; select an optical point to use the mounts",
            }

    @staticmethod
    def _state_is_moving(state) -> bool:
        try:
            return int(state) == int(DevState.MOVING)
        except (TypeError, ValueError):
            return "MOVING" in str(state).upper()

    @staticmethod
    def _is_flipper_role(role) -> bool:
        normalized_role = str(role).lower()
        return "shutter" in normalized_role or "flipper" in normalized_role

    @staticmethod
    def _is_main_aperture_role(role) -> bool:
        return str(role).strip().lower().startswith("mainlaserdiaphragm")

    def _normalise_working_rule(self):
        """Expose the effective Working preset to every client.

        Old Tango database registrations may contain a camera-observation
        flipper route in the Working rule. Working always means an open beam:
        all diaphragms are fully open and all configured shutters are down.
        The registered wave-plate and translation targets remain authoritative.
        """

        rules = getattr(self, "controller_rules", None) or {}
        working_rule = rules.get("working")
        if not isinstance(working_rule, dict):
            return
        for role in (getattr(self, "ds_dict", None) or {}):
            normalized_role = str(role).lower()
            if "diaphragm" in normalized_role:
                working_rule[role] = 100.0
            elif self._is_flipper_role(role):
                working_rule[role] = 1.0

    @staticmethod
    def _fresh_flipper_command_state(device):
        try:
            proxy = device.getDeviceProxy()
        except AttributeError:
            return str(device.commanded_flipper_state).strip().upper()
        original_source = proxy.get_source()
        direct_source = getattr(type(original_source), "DEV", None)
        try:
            if direct_source is not None:
                proxy.set_source(direct_source)
            return str(
                proxy.read_attribute("commanded_flipper_state").value
            ).strip().upper()
        finally:
            if direct_source is not None:
                proxy.set_source(original_source)

    def _route_flipper_targets(self, point_name, force_down=False):
        point_rule = self.controller_rules.get(point_name, {})
        device_map = getattr(self, "ds_dict", None) or {}
        camera = str(device_map.get('Camera','')).lower()
        camera_number = 1 if 'cam1' in camera else 2 if 'cam2' in camera else None
        if camera_number is not None:
            required = {'Shutter1':1. if force_down or camera_number==2 else -1.,
                        'Shutter2':1. if force_down or camera_number==1 else -1.}
            missing = set(required).difference(device_map)
            if missing:
                raise RuntimeError(f'Camera {camera_number} route requires registered '+', '.join(sorted(missing)))
            if not force_down:
                for role, target in required.items():
                    if role not in point_rule or float(point_rule[role]) != target:
                        raise RuntimeError(f'{point_name}: Camera {camera_number} requires {role}={target:g}')
        if force_down:
            targets = [
                (role, 1.0)
                for role in device_map
                if self._is_flipper_role(role)
            ]
        else:
            targets = [
                (role, float(target))
                for role, target in point_rule.items()
                if self._is_flipper_role(role) and role in device_map
            ]
        if any(target not in (-1.,1.) for _,target in targets):
            raise RuntimeError(f'{point_name}: flipper targets must be -1 (UP) or +1 (DOWN)')
        # Confirm the intercepting screen first, then clear the other screen.
        # This makes LP2 S2-UP precede S1-DOWN independently of dict order.
        if not force_down:
            targets.sort(key=lambda item: item[1] != -1.0)
        return targets

    def _command_route_flippers(self, point_name, force_down=False):
        targets = self._route_flipper_targets(point_name,force_down)
        for role, target in targets:
            expected = "UP_BLOCKED" if target == -1.0 else "DOWN_CLEAR"
            self._raise_if_cancelled()
            progress = getattr(self, "_search_progress", None)
            if (getattr(self, "cgc", False) or force_down) and isinstance(
                progress, dict
            ):
                progress.update({
                    "phase": "applying_point",
                    "point": point_name,
                    "optical_role": role,
                    "optical_target": target,
                    "message": (
                        f"Lowering {role} for Working; verifying {expected}"
                        if force_down else
                        f"Routing {role} for {point_name}; verifying {expected}"
                    ),
                })
            device = self._device_for_role(role)
            try:
                if self._fresh_flipper_command_state(device) == expected:
                    continue
                result = device.move_axis_abs(target)
                error = self._command_error(result)
                if error:
                    raise RuntimeError(error)
                actual = self._fresh_flipper_command_state(device)
                if actual != expected:
                    raise RuntimeError(
                        f"commanded state is {actual}, expected {expected}"
                    )
            except Exception as error:
                raise RuntimeError(
                    f"could not apply controller point {point_name}: {role}: {error}"
                ) from error

    @staticmethod
    def _fresh_point_optics_lifecycle(device):
        """Read preset readiness directly; a cached ON must not clear a route."""
        attributes = ('hardware_connection_state', 'initialization_state',
                      'hardware_lifecycle_status')
        try:
            proxy = device.getDeviceProxy()
        except AttributeError:
            state = str(getattr(device, 'state', 'UNKNOWN')).strip().upper()
            values = [str(getattr(device, name, '')).strip().upper() for name in attributes]
        else:
            original_source = proxy.get_source()
            direct_source = getattr(type(original_source), 'DEV', None)
            if direct_source is None:
                raise RuntimeError('preset optic does not expose a direct-read source')
            try:
                proxy.set_source(direct_source)
                state = str(proxy.state()).strip().upper()
                values = []
                for name in attributes:
                    try:
                        values.append(str(proxy.read_attribute(name).value).strip().upper())
                    except Exception:
                        # Older motor servers may have no lifecycle attributes.
                        # Their fresh native ON remains mandatory below.
                        values.append('')
            finally:
                proxy.set_source(original_source)
        connection, initialization, detail = values
        state = state.rsplit('.', 1)[-1]
        ready = (state == 'ON'
                 and connection not in {'DISCONNECTED', 'POWER_OFF', 'POWER_STATUS_UNAVAILABLE', 'UNKNOWN'}
                 and initialization in {'', 'SUCCEEDED'}
                 and (connection == 'READY' or initialization == 'SUCCEEDED'
                      or not connection and not initialization))
        return {'state': state, 'connection': connection,
                'initialization': initialization, 'detail': detail, 'ready': ready}

    def _ensure_point_optics_ready(self, point_name, targets, route_targets):
        """One operational init of connected STANDBY optics, never mounts/camera."""
        selected = []
        for role, _target in list(route_targets) + list(targets):
            normalized = str(role).lower()
            if (role not in self.ds_dict or not (self._is_flipper_role(role)
                    or any(kind in normalized for kind in ('diaphragm', 'halfwave', 'translation')))):
                raise RuntimeError(f'{point_name}: {role} is not a registered preset optic')
            if role not in selected:
                selected.append(role)
        devices = []
        for role in selected:
            self._raise_if_cancelled()
            device = self._device_for_role(role)
            lifecycle = self._fresh_point_optics_lifecycle(device)
            if not lifecycle['ready'] and not (
                    lifecycle['state'] == 'STANDBY'
                    and lifecycle['connection'] in {'CONNECTED', 'READY'}
                    and lifecycle['initialization'] in {'NOT_REQUESTED', 'SUCCEEDED', ''}):
                detail = lifecycle['detail'] or lifecycle['state']
                raise RuntimeError(f'{point_name}: {role} is not ready: {detail}')
            devices.append((role, device, lifecycle))
        # Check every role before any initialization or optical movement. Only
        # the normal turn_on operation is permitted: no retries/restarts/home.
        for role, device, lifecycle in devices:
            self._raise_if_cancelled()
            if lifecycle['ready']:
                continue
            self._search_progress = {
                **getattr(self, '_search_progress', {}),
                'phase': 'preparing_point_optics', 'point': point_name,
                'optical_role': role, 'message': f'Preparing {role} for {point_name}',
            }
            error = self._command_error(device.turn_on())
            fresh = self._fresh_point_optics_lifecycle(device)
            if error or not fresh['ready']:
                detail = error or fresh['detail'] or fresh['state']
                raise RuntimeError(f'{point_name}: {role} did not initialise: {detail}')
        # Initialization can take time or share a backend. Recheck the whole
        # preset immediately before the first route/position command.
        for role, device, _lifecycle in devices:
            self._raise_if_cancelled()
            fresh = self._fresh_point_optics_lifecycle(device)
            if not fresh['ready']:
                detail = fresh['detail'] or fresh['state']
                raise RuntimeError(f'{point_name}: {role} is no longer ready: {detail}')

    def _apply_point(self, point_name: str, config: Dict):
        self._raise_if_cancelled()
        working_point = str(point_name).strip().lower() == "working"
        manual_point = bool(config.get('_manual_point_application'))
        # Validate every flipper target before preparing or moving any optic.
        route_targets = self._route_flipper_targets(point_name, force_down=working_point)
        # Route the selected camera before changing apertures or propagation
        # plane. Each controller's registered rules specify the exact flipper
        # combination; the topology cannot be derived from point number.
        # Numbered presets retain their deterministic optical sequence.
        # Working moves its independent axes concurrently and routes last.
        targets = [
            (role, value)
            for role, value in self.controller_rules[point_name].items()
            if not self._is_flipper_role(role)
            and (working_point or manual_point or not self._is_main_aperture_role(role))
        ]
        if config.get("mode") == "source_staged" and not working_point and not manual_point:
            # The source ladder controls DM itself. Each point selects the
            # camera route and opens both test irises before one is scanned.
            targets = [(role, 100.0) for role in ("CrimpingDiaphragm1", "CrimpingDiaphragm2")]
        if working_point:
            # Working is the safe open-beam preset. Enforce 100% for every
            # configured diaphragm even if an older database rule is stale or
            # omits one.
            configured_roles = list(getattr(self, "ds_dict", {}))
            diaphragm_roles = []
            for role in configured_roles + [role for role, _value in targets]:
                if "diaphragm" in str(role).lower() and role not in diaphragm_roles:
                    diaphragm_roles.append(role)
            targets = (
                [(role, 100.0) for role in diaphragm_roles]
                + [
                    (role, value)
                    for role, value in targets
                    if "diaphragm" not in str(role).lower()
                ]
            )
            configured_wave_plates = [
                role for role in configured_roles
                if "halfwave" in str(role).lower()
            ]
            target_roles = {role for role, _value in targets}
            missing_wave_plates = [
                role for role in configured_wave_plates
                if role not in target_roles
            ]
            if missing_wave_plates:
                raise RuntimeError(
                    "could not apply Working: no registered working target for "
                    + ", ".join(missing_wave_plates)
                )
        if manual_point:
            self._ensure_point_optics_ready(point_name, targets, route_targets)
        if working_point:
            self._move_working_optics(targets, {**config, "_working_point": True})
            # The flipper server publishes DOWN_CLEAR only after the physical
            # movement has completed. _command_route_flippers reads it back
            # directly and refuses to publish Working on any mismatch.
            self._command_route_flippers(point_name, force_down=True)
        else:
            self._command_route_flippers(point_name)
            self._move_numbered_point_optics(point_name, targets, config)
        # Publish the point only after every child has reached its readback.
        # Both clients use this as the source of truth for the mount interlock.
        self._raise_if_cancelled()
        self._publish_active_point(point_name)

    def _move_point_optic(self, role, device, value, config):
        self._raise_if_cancelled()
        if isinstance(value, (list, tuple)) and len(value) == 2:
            self._move_multi_axis(device, value, config)
            return
        target = float(value)
        if "diaphragm" in role.lower() and target == 100.0:
            config = {**config, "position_tolerance": max(
                float(config.get("position_tolerance", 0.05)), 1.0
            )}
        self._move_single_axis(device, target, config)

    def _move_working_optics(self, targets, config):
        by_device = {}
        for role, value in targets:
            device = self._device_for_role(role)
            by_device.setdefault(id(device), []).append((role, device, value))
        if not by_device:
            return

        def move_device(operations):
            failures = []
            for role, device, value in operations:
                try:
                    self._move_point_optic(role, device, value, config)
                except (SearchCancelled, AxisStopUnconfirmed):
                    raise
                except Exception as error:
                    failures.append(f"{role}: {error}")
            return failures

        progress = getattr(self, "_search_progress", None)
        if isinstance(progress, dict):
            progress.update({
                "phase": "applying_point", "point": "working",
                "message": "Moving Working optics in parallel",
            })
        failures = []
        cancelled = False
        with ThreadPoolExecutor(max_workers=min(8, len(by_device))) as executor:
            futures = [executor.submit(move_device, items) for items in by_device.values()]
            for future in as_completed(futures):
                try:
                    failures.extend(future.result())
                except SearchCancelled:
                    cancelled = True  # Join all other workers, including the OWIS stop.
        if cancelled:
            raise SearchCancelled()
        self._raise_if_cancelled()
        if failures:
            raise RuntimeError("could not fully apply Working: " + "; ".join(failures))

    def _move_numbered_point_optics(self, point_name, targets, config):
        def priority(item):
            role = item[0].lower()
            return 0 if "diaphragm" in role else 1 if "translation" in role else 2

        deferred_errors = []
        for role, value in sorted(targets, key=priority):
            self._raise_if_cancelled()
            if getattr(self, "cgc", False):
                self._search_progress.update({
                    "phase": "applying_point", "point": point_name,
                    "optical_role": role, "optical_target": value,
                    "message": f"Moving optics to {point_name}: {role} -> {value}",
                })
            if (config.get("_camera_verified_roles_validated")
                    and role in config.get("camera_verified_roles", [])):
                self.info(
                    f"Keeping {role} in its current position for {point_name}; "
                    "the automatic measurement will verify the Basler centroid "
                    "after the complete optical preset is applied."
                )
                continue
            try:
                self._move_point_optic(role, self._device_for_role(role), value, config)
            except (SearchCancelled, AxisStopUnconfirmed):
                raise
            except Exception as error:
                if "diaphragm" in role.lower():
                    deferred_errors.append(f"{role}: {error}")
                    continue
                raise RuntimeError(
                    f"could not apply controller point {point_name}: {role}: {error}"
                ) from error
        if deferred_errors:
            raise RuntimeError(
                f"could not fully apply {point_name} after attempting all diaphragms: "
                + "; ".join(deferred_errors)
            )

    def _publish_active_point(self, point_name: str):
        self._active_point = point_name
        group_index = optical_point_group(point_name)
        self._actuator_initialization_status = {
            "phase": "point_selected" if group_index else "idle",
            "group": group_index,
            "message": (
                f"Point selected; Start automatic search prepares Standa pair {group_index}"
                if group_index
                else "Start automatic search selects its optical sequence and prepares the mounts"
            ),
        }

    @staticmethod
    def _fresh_camera_values(camera, *attribute_names):
        """Read camera attributes directly, bypassing the Taurus polling cache."""

        try:
            proxy = camera.getDeviceProxy()
        except AttributeError:
            return {
                attribute_name: getattr(camera, attribute_name)
                for attribute_name in attribute_names
            }
        original_source = proxy.get_source()
        direct_source = getattr(type(original_source), "DEV", None)
        if direct_source is None:
            raise RuntimeError("camera proxy does not expose a direct-read source")
        try:
            proxy.set_source(direct_source)
            return {
                attribute_name: proxy.read_attribute(attribute_name).value
                for attribute_name in attribute_names
            }
        finally:
            proxy.set_source(original_source)

    @staticmethod
    def _fresh_camera_image(camera):
        """Take a direct image snapshot, bypassing any Taurus polling cache."""

        value = DS_LaserPointing._fresh_camera_values(camera, "image")["image"]
        return np.array(value, copy=True)

    def _read_beam_shape(self):
        """Return the contour score calculated for the latest point sample."""

        shape = getattr(self, "_last_beam_shape", None)
        if shape is None:
            raise LaserNotVisible("no recent beam-contour measurement is available")
        return shape

    def _measure_point(self, point_name: str, config: Dict):
        if getattr(self, "_active_point", None) != point_name:
            if getattr(self, "cgc", False):
                self._search_progress.update({
                    "phase": "applying_point",
                    "point": point_name,
                    "message": f"Moving optics to {point_name}",
                })
            self._apply_point(point_name, config)
        # Motion completion is readback-driven. This short wait only ensures
        # Basler has published a frame acquired after the final movement.
        self._interruptible_sleep(config["camera_frame_wait_s"])
        camera = self.devices[self.ds_dict["Camera"]]
        self._last_beam_shape = None
        self._last_profile_image = None
        self._last_profile_frame_ids = []
        self._last_profile_frames = []
        profile = self._fresh_camera_values(
            camera,
            "center_gravity_threshold",
            "width",
            "height",
        )
        contour_profile = camera_contour_profile(
            self.ds_dict["Camera"], profile["center_gravity_threshold"]
        )
        profile_arguments = {
            **contour_profile,
            "width": int(profile["width"]),
            "height": int(profile["height"]),
        }
        frames = []
        for sample_index in range(config["samples"]):
            if getattr(self, "cgc", False):
                self._search_progress.update({
                    "phase": "capturing_profiles",
                    "point": point_name,
                    "sample": sample_index + 1,
                    "samples": config["samples"],
                    "message": (
                        f"Capturing beam profile at {point_name}: "
                        f"frame {sample_index + 1}/{config['samples']}"
                    ),
                })
            retries_remaining = config["invalid_frame_retries"]
            while True:
                self._raise_if_cancelled()
                try:
                    acquisition = self._fresh_camera_values(
                        camera, "isgrabbing"
                    )
                    if not bool(acquisition["isgrabbing"]):
                        raise ValueError("camera acquisition is stopped")
                    frame = self._fresh_camera_image(camera)
                    if frame.size == 0 or frame.ndim < 2:
                        raise ValueError("camera returned an empty frame")
                    if config.get("alignment_objective") == "centering" or config.get("mode") == "capture_staged":
                        hashes = getattr(self, "_alignment_frame_hashes", None)
                        if hashes is None:
                            hashes = self._alignment_frame_hashes = deque(maxlen=64)
                        digest = hashlib.blake2b(frame.tobytes(), digest_size=16).digest()
                        if digest in hashes:
                            raise ValueError("duplicate camera frame cannot confirm independent measurements")
                    # A valid camera transfer can still contain no usable
                    # beam after an optical or actuator move. Do not let that
                    # frame poison the median profile; consume the existing
                    # invalid-frame retry budget and wait for another frame.
                    beam_contour_symmetry([frame], **profile_arguments)
                    if config.get("alignment_objective") == "centering" or config.get("mode") == "capture_staged":
                        hashes.append(digest)
                    frames.append(frame)
                    break
                except Exception as error:
                    if retries_remaining <= 0:
                        raise LaserNotVisible(
                            f"Basler frame is unavailable at {point_name}: {error}"
                        ) from error
                    retries_remaining -= 1
                    self._interruptible_sleep(max(
                        config["camera_frame_wait_s"],
                        config["sample_interval_s"],
                    ))
            if sample_index + 1 < config["samples"]:
                self._interruptible_sleep(config["sample_interval_s"])
        profile_diagnostics = {}
        try:
            if getattr(self, "cgc", False):
                self._search_progress.update({
                    "phase": "calculating_profiles",
                    "point": point_name,
                    "message": (
                        f"Calculating nine iso-intensity profiles at {point_name}"
                    ),
                })
            profile_diagnostics = {
                **profile_arguments,
                "frame_shapes": [list(np.asarray(frame).shape) for frame in frames],
                "frame_peaks": [float(np.max(frame)) for frame in frames],
            }
            shape = beam_contour_symmetry(
                frames,
                include_preview=True,
                **profile_arguments,
            )
        except Exception as error:
            raise LaserNotVisible(
                f"Basler beam contours are invalid at {point_name}: {error}; "
                f"profile input={profile_diagnostics}"
            ) from error
        self._last_beam_shape = shape
        if config.get("centering_strategy") == "learned_response":
            self._last_profile_image = np.median(np.stack(frames), axis=0)
            self._last_profile_frame_ids = [hashlib.blake2b(frame.tobytes(), digest_size=16).hexdigest() for frame in frames]
            if config.get('shape_metric') == 'elliptical_intensity':
                self._last_profile_frames = [np.array(frame,copy=True) for frame in frames]
        return tuple(shape["alignment_centroid"] if config.get("alignment_objective") == "centering"
                     else shape["shape_centroid"])

    def _interruptible_sleep(self, duration: float):
        if duration > 0 and self._search_stop.wait(duration):
            raise SearchCancelled()
        self._raise_if_cancelled()

    def _wait_if_paused(self):
        pause = getattr(self, "_search_pause", None)
        if pause is None or not pause.is_set():
            return
        if not getattr(self, "_pause_active", False):
            self._pause_active = True
            self._progress_before_pause = dict(self._search_progress)
            self._search_status = "paused"
            self._search_progress = {
                "phase": "paused",
                "session_id": self._search_session_id,
                "resume_phase": self._progress_before_pause.get("phase", ""),
                "message": (
                    "Paused at a safe checkpoint; Continue resumes this same search"
                ),
            }
            self._record_alignment_event(
                "paused",
                resume_phase=self._progress_before_pause.get("phase", ""),
            )
        while pause.is_set():
            if self._search_stop.wait(0.2):
                raise SearchCancelled()
        if self._search_stop.is_set():
            raise SearchCancelled()
        self._search_status = "running"
        self._search_progress = {
            **self._progress_before_pause,
            "resumed_at_utc": self._utc_now(),
        }
        self._pause_active = False
        self._record_alignment_event("resumed")

    def _raise_if_cancelled(self):
        if self._search_stop.is_set():
            raise SearchCancelled()
        self._wait_if_paused()
        if self._search_stop.is_set():
            raise SearchCancelled()

    def execute_action(self, action: float, device: Device, relative=False, threaded=False):
        """Compatibility helper retained for external scripts."""
        if threaded:
            Thread(
                target=self.execute_action,
                args=(action, device, relative, False),
                daemon=True,
            ).start()
        elif relative:
            device.move_axis_rel(action)
        else:
            device.move_axis_abs(action)

    def stop_opts(self):
        self.stop_automatic_search()


if __name__ == "__main__":
    DS_LaserPointing.run_server()
