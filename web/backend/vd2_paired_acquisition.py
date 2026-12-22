"""VD2 paired measurement owns a single RemoteEx stream and its raw archive."""
from dataclasses import asdict, dataclass, replace
import base64
import json
import math
from pathlib import Path
import threading
import time
from uuid import uuid4

import numpy as np

from DeviceServers.instruments.dg645.vd2_timing import uses_flash_lamp
from utilities.dataio.hamamatsu_file_opener import HamamatsuFileOpener
from utilities.dataio.hamamatsu_his_calibration import embed_his_wavelengths, relative_delays
from vd2_measurement_protocol import Vd2MeasurementProtocol, _utc_now
from vd2_paired_analysis import BLOCK_PAIRS, DetectorROI, ERROR_CONFIRMATIONS, PairedAnalysis
from vd2_paired_kinetics import KineticAnalysis, METHODS, SpectralBand
from vd2_paired_spectral import METHOD as SPECTRAL_METHOD, PRECISION_AXES, TRACE_UPDATE_PAIRS, SpectralPairAnalysis
from vd2_paired_sequence import frames, native_capture, sequence_header
from vd2_paired_storage import BruitRequired, PairedRecording, load_dark_reference
from vd2_spectral_calibration import camera_geometry, wavelength_calibration
from vd2_project_manifest import is_bruit_id, record_paired_project_run
from vd2_tango_optics import paired_capture_clock


MAX_PAIRS = 10_000
FRAME_TIMEOUT_S = 5
TRIGGER_SOURCES = {"internal": 0, "external_rising": 1, "external_falling": 2}


def target_error(value):
    if type(value) not in {int, float} or not math.isfinite(value) or not 0 < value <= 1000:
        raise ValueError("Target error must be above 0 and at most 1000 mOD")
    return float(value)


@dataclass(frozen=True)
class PairedRequest:
    output_root: str
    sample_name: str
    reuse_bruit: str
    mode: str
    first_map_with_electrons: bool
    pair_limit: int | None
    target_mod: float | None
    trigger_source: str
    roi: DetectorROI | None
    band: SpectralBand | None = None
    method: str = "mean_pair_od"
    sam_surface_percent: float = 3.0
    native_sequence: bool = False
    sample_description: str = ""
    delay_range: tuple[float, float] | None = None
    precision_axis: str = "kinetics"
    guided: bool = False
    reference_calibration_key: str | None = None
    sample_voice: dict | None = None
    photodiode_mode: str = "off"

    @classmethod
    def from_payload(cls, payload, allowed_root):
        photodiode = payload.get("photodiode_mode", "off")
        if photodiode not in ("off", "record", "correct"):
            raise ValueError("Select a valid photodiode capture mode")
        mode = payload["mode"]
        if mode not in ("fixed", "precision"):
            raise ValueError("Choose fixed pairs or ROI precision")
        first = payload["first_map_with_electrons"]
        if type(first) is not bool:
            raise ValueError("Select whether the first frame has electrons")
        limit = payload["pair_limit"]
        if not (mode == "precision" and limit is None) and (type(limit) is not int or not 1 <= limit <= MAX_PAIRS):
            raise ValueError(f"Pair limit must be an integer between 1 and {MAX_PAIRS}")
        source = payload["trigger_source"]
        if source not in tuple(TRIGGER_SOURCES):
            raise ValueError("Select a supported 5 Hz trigger source")
        if type(payload["output_root"]) is not str or type(payload["sample_name"]) is not str:
            raise ValueError("Select a project folder and sample name")
        root = allowed_root(payload["output_root"])
        run = Vd2MeasurementProtocol._build_request("ABSORPTION", 2 * (limit or 1), root, payload["sample_name"],
                                                   payload.get("sample_description", ""), sample_voice=payload.get("sample_voice"))
        folder = Path(run.output_root).resolve()
        if not folder.is_dir() or not (folder / run.run_name).resolve().is_relative_to(folder):
            raise ValueError("Sample path must be inside an existing project folder")
        noise = payload["reuse_bruit"]
        if noise not in ("latest", "none") and not is_bruit_id(noise):
            raise ValueError("Select a supported Noise Source")
        roi = DetectorROI.from_payload(payload["roi"]) if payload["roi"] is not None else None
        method = payload.get("method", "mean_pair_od")
        band_payload = payload.get("band")
        axis, delay = "kinetics", None
        if method == SPECTRAL_METHOD and isinstance(band_payload, dict):
            band_payload = band_payload.copy()
            axis = band_payload.pop("precision_axis", axis)
            delay = band_payload.pop("delay_range", delay)
        band = SpectralBand.from_payload(band_payload) if band_payload is not None else None
        if method not in (*METHODS, SPECTRAL_METHOD) or (band is None and method != "mean_pair_od"):
            raise ValueError("Choose an OD method and a calibrated spectral band")
        if axis not in PRECISION_AXES:
            raise ValueError("Select kinetics, spectrum, or both for the precision target")
        if delay is not None:
            if (not isinstance(delay, (tuple, list)) or len(delay) != 2
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in delay)
                    or delay[0] >= delay[1]):
                raise ValueError("Enter an increasing, finite delay range")
            delay = tuple(map(float, delay))
        surface = payload.get("sam_surface_percent", 3.0)
        if type(surface) not in (int, float) or not math.isfinite(surface) or not 0 < surface <= 100:
            raise ValueError("SAM surface threshold must be above 0 and at most 100%")
        if mode == "precision" and roi is None and band is None:
            raise ValueError("Select a calibrated spectral band or a camera ROI")
        threshold = target_error(payload["target_mod"]) if mode == "precision" else None
        return cls(str(folder), run.run_name, noise, mode, first, limit, threshold, source, roi,
                   band, method, float(surface), mode == "fixed", run.sample_description, delay, axis, sample_voice=run.sample_voice,
                   photodiode_mode=photodiode)


def _profile_analysis(request, dark, calibrated_columns=None):
    restrict_reference = request.reference_calibration_key is not None
    if request.method == SPECTRAL_METHOD:
        return SpectralPairAnalysis(dark.image, dark.wavelengths, dark.timedelays, request.band,
                                    request.delay_range, request.precision_axis, calibrated_columns, restrict_reference,
                                    roi=request.roi)
    return KineticAnalysis(dark.image, dark.wavelengths, dark.timedelays, request.band,
                           request.method, request.sam_surface_percent, dark.roi_blocks, restrict_reference)


def _dark_matches(api, current, artifact, native):
    old = (artifact.get("machine_before") or {}).get("streak_control", {}).get("values", {})
    for name in ("time_range", "streak_mode", "gate_mode", "mcp_gain"):
        if old.get(name) in (None, "") or old[name] != current.get(name):
            return False
    exposure = "acquire_exposure_time" if native else "live_exposure_time"
    return bool(old.get("acquire_exposure_time") and api.equivalent(
        "acquire_exposure_time", old["acquire_exposure_time"], current.get(exposure)
    ))


def _validate_illuminated_settings(api, camera, current, native):
    if not native:
        for parameter in ("RecurFilter", "RecurFilter2"):
            if api._remoteex_readback(camera, f"CamParamGet(Live,{parameter})") != "0":
                raise ValueError("Turn off Live rolling average before paired acquisition")
    if str(current.get("streak_mode")).lower() != "operate":
        raise ValueError("Set the streak camera to Operate before paired acquisition")
    for shutter in ("streak_shutter", "spectrograph_shutter"):
        if str(current.get(shutter)).lower() != "open":
            raise ValueError(f"Verify {shutter} open before paired acquisition")


def _raw_frame(payload, shape):
    width, height = payload["width"], payload["height"]
    size = payload["bytes_per_pixel"]
    if (width, height) != shape or size not in (1, 2, 4):
        raise ValueError("Camera data format or geometry differs from Bruit")
    raw = base64.b64decode(payload["pixels_b64"], validate=True)
    if len(raw) != width * height * size:
        raise ValueError("RemoteEx returned a truncated raw image")
    image = np.frombuffer(raw, dtype=f"<u{size}").reshape(height, width).T
    sequence, timestamp = payload.get("sequence"), payload.get("timestamp_ms")
    if type(sequence) is not int or not 0 <= sequence <= 2_147_483_647:
        sequence = -1
    if type(timestamp) not in (int, float) or not math.isfinite(timestamp):
        timestamp = math.nan
    return image, sequence, timestamp


def _preview(image, sequence):
    low, high = np.percentile(image, (1, 99))
    display = np.clip((image.T.astype(np.float32) - low) * (255 / max(1, high - low)), 0, 255).astype("u1")
    return {"success": True, "frame_available": True, "stream_state": "acquiring",
            "width": image.shape[0], "height": image.shape[1], "frame_sequence": sequence,
            "pixels_b64": base64.b64encode(display.tobytes()).decode("ascii"),
            "received_at": _utc_now()}


class PairedAcquisition:
    def __init__(self, *, clock=paired_capture_clock, dark_reader=load_dark_reference,
                 project_writer=record_paired_project_run, auto_treatment=None):
        self._clock = clock
        self._dark_reader = dark_reader
        self._project_writer = project_writer
        self._auto_treatment = auto_treatment
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._state = {"status": "idle", "active": False}
        self._audit = None
        self._preview = None
        self._preview_bruit = None

    def status(self):
        with self._lock:
            return self._state.copy()

    def preview(self):
        with self._lock:
            if not self._state["active"]:
                return None
            return self._preview or {"success": True, "frame_available": False,
                                     "stream_state": self._state["status"]}

    def preview_bruit(self):
        with self._lock:
            return self._preview_bruit if self._state["active"] else None

    def _update(self, **fields):
        with self._lock:
            self._state.update(fields)
            audit = self._audit if fields.get("active") is False else None
            final = self._state.copy() if audit is not None else None
            if audit is not None:
                self._audit = None
            if fields.get("active") is False:
                self._preview_bruit = None
        if audit is not None:
            audit("VD2 paired acquisition", final)

    def start(self, api, request):
        from audit_log import capture_background_activity

        audit = capture_background_activity()
        with self._lock:
            if self._state["active"]:
                raise ValueError("Paired acquisition already owns the camera")
            job = uuid4().hex
            self._stop = threading.Event()
            self._preview = None
            self._preview_bruit = None
            self._audit = audit
            self._state = {
                "job_id": job, "status": "preparing", "active": True, "stage": "Checking Bruit and camera",
                "sample_name": request.sample_name, "mode": request.mode,
                "sample_description": request.sample_description, "requested_at": _utc_now(),
                "pair_limit": request.pair_limit, "first_map_with_electrons": request.first_map_with_electrons,
                "trigger_source": request.trigger_source, "method": request.method,
                "photodiode_mode": request.photodiode_mode,
                "band": asdict(request.band) if request.band else None,
                "delay_range": request.delay_range, "precision_axis": request.precision_axis,
                "capture": "sequence" if request.native_sequence else "stream", "time_scale": "",
                "target_mod": request.target_mod, "estimate_mod": None, "error_mod": None,
                "pairs_recorded": 0, "frames_recorded": 0, "roi_pairs": 0, "h5_path": None, "error": "",
            }
            self._thread = threading.Thread(target=self._run, args=(api, request, job),
                                            name="vd2-paired-acquisition", daemon=True)
            try:
                self._thread.start()
            except BaseException:
                self._audit = None
                self._state.update(status="failed", active=False)
                raise
            return self._state.copy()

    def wait(self, timeout):
        if self._thread:
            self._thread.join(timeout)

    def stop(self, job):
        with self._lock:
            self._assert_job(job)
            self._stop.set()
            return self._state.copy()

    def set_target(self, job, value):
        with self._lock:
            self._assert_job(job)
            if self._state["mode"] != "precision" or self._stop.is_set():
                raise ValueError("An active precision measurement is required")
            self._state["target_mod"] = target_error(value)
            self._state.pop("precision_first_met_pair", None)
            return self._state.copy()

    def _assert_job(self, job):
        if self._state.get("job_id") != job or not self._state["active"]:
            raise ValueError("Paired measurement is no longer active")

    def _run(self, api, request, job):
        if getattr(api, "VD2_COORDINATOR_DEVICE", None):
            self._run_direct(api, request, job)
            return
        recording = analysis = kinetics = None
        bruit_required = False
        stop_reason = "operator_stop"
        errors = []
        try:
            root = Path(request.output_root)
            if request.photodiode_mode != "off":
                raise ValueError("WaveSurfer capture requires direct Tango paired acquisition")
            camera = api._proxy()
            camera.set_timeout_millis(4000)
            api._assert_preparation_idle(camera, ignore_paired=True)
            machine = api._machine_snapshot(camera)
            camera_only = getattr(api, "VD2_CAMERA_ONLY", False)
            current = machine["streak_control"].get("values", {})
            if request.band and not request.native_sequence and not api.equivalent(
                "acquire_exposure_time", current.get("acquire_exposure_time"), current.get("live_exposure_time")
            ):
                raise ValueError("Set Live exposure to the Acquire exposure before precision Measurement")
            def compatible(artifact):
                return _dark_matches(api, current, artifact, request.native_sequence)
            dark_options = {"compatible": compatible} if self._dark_reader is load_dark_reference else {}
            dark = self._dark_reader(root, request.sample_name, request.reuse_bruit,
                                     None if request.band else request.roi,
                                     request.mode == "precision" or bool(request.band), self._stop,
                                     **dark_options)
            if dark is None or self._stop.is_set():
                return
            if not compatible(dark.artifact):
                raise BruitRequired("Record Bruit with the selected acquisition exposure and camera settings")
            _validate_illuminated_settings(api, camera, current, request.native_sequence)
            commands = ("StartSequence", "SaveCurrentSequence", "StopSequence") if request.native_sequence else (
                "StartPairedLive", "ReadPairedLiveFrame", "StopPairedLive")
            for command in commands:
                try:
                    camera.command_query(command)
                except Exception as exc:
                    raise RuntimeError(f"Paired camera command unavailable before warm-up: {command}") from exc
            dark = replace(dark, timedelays=relative_delays(dark.timedelays))
            if request.band or camera_only:
                axis, calibration_id, valid_columns = wavelength_calibration(dark.description, machine, api.KYMERA_DEVICE)
                dark = replace(dark, wavelengths=np.asarray(axis))
                machine["spectral_calibration_id"] = calibration_id
                if valid_columns is not None:
                    machine["spectral_valid_columns"] = valid_columns
                    if request.band:
                        low, high = (axis[column] for column in valid_columns)
                        if (request.band.center_nm - request.band.half_width_nm < min(low, high)
                                or request.band.center_nm + request.band.half_width_nm > max(low, high)):
                            raise ValueError("Selected wavelength band is outside the measured wavelength span")
            if request.band:
                kinetics = _profile_analysis(request, dark)
            folder = (root / request.sample_name).resolve()
            if not folder.is_relative_to(root):
                raise ValueError("Sample path is outside the project folder")
            folder.mkdir(exist_ok=True)
            file = folder / f"PAIRED-{job}.h5"
            analysis = PairedAnalysis(dark.image, None if request.band else request.roi, dark.roi_blocks)
            recording = PairedRecording(file, dark, asdict(request), machine)
            self._update(h5_path=str(file), bruit_artifact_id=dark.identity, time_scale=dark.time_scale,
                         stage="Warming lamp at 10 Hz")
            if request.native_sequence:
                source = file.with_suffix(".his")
                self._update(his_path=str(source))
                completed = native_capture(api, camera, self._clock, TRIGGER_SOURCES[request.trigger_source],
                                           self._stop, 2 * request.pair_limit, source, self._update)
                if completed:
                    if camera_only:
                        self._calibrate_sequence(api, camera, source, request, machine, dark)
                    else:
                        embed_his_wavelengths(source, zero_time=True)
                    self._archive_sequence(source, request, dark, recording, analysis, kinetics)
                    stop_reason = "pair_count_reached"
                return
            attempted = False

            def arm():
                nonlocal attempted
                attempted = True
                camera.command_inout("StartPairedLive")

            try:
                if not self._stop.is_set():
                    with self._clock(api, camera, TRIGGER_SOURCES[request.trigger_source], self._stop, arm) as running:
                        if running:
                            self._update(status="acquiring", stage="Recording 10 Hz pairs")
                            stop_reason = self._read_pairs(camera, request, recording, analysis, kinetics)
            except Exception as exc:
                errors.append(str(exc))
            finally:
                # The clock context has paused DG645 before returning the camera.
                if attempted:
                    try:
                        camera.command_inout("StopPairedLive")
                    except Exception as exc:
                        errors.append(f"Camera stop unverified: {exc}")
        except BruitRequired as exc:
            bruit_required = True
            errors.append(str(exc))
        except Exception as exc:
            errors.append(str(exc))
        finally:
            self._finish(root, request, recording, analysis, kinetics, errors, stop_reason, bruit_required)

    def _finish(self, root, request, recording, analysis, kinetics, errors, stop_reason, bruit_required, machine=None):
        if kinetics is not None and recording is not None:
            try:
                kinetics.calculate()
                self._publish_kinetics(kinetics)
            except Exception as exc:
                errors.append(f"Kinetics calculation failed: {exc}")
        final = "bruit_required" if bruit_required else "failed" if errors else "stopped" if stop_reason == "operator_stop" else "completed"
        result = {"status": final, "stop_reason": "fault" if errors else stop_reason,
                  "completed_at": _utc_now(), "error": " | ".join(errors)}
        if recording:
            self._update(status="saving", stage="Finalizing paired H5")
            try:
                summary = {**self.status(), **result, "active": False}
                recording.finish(analysis, summary, kinetics)
            except Exception as exc:
                result.update(status="failed", stop_reason="fault",
                              error=" | ".join(filter(None, (result["error"], f"H5 finalization failed: {exc}"))))
            else:
                if machine is not None:
                    try:
                        from vd2_paired_export import write_paired_metadata
                        result.update(write_paired_metadata(summary["h5_path"], summary, machine))
                    except (OSError, ValueError, RuntimeError) as exc:
                        result["export_warning"] = f"H5 saved; JSON metadata unavailable: {exc}"
                if summary["frames_recorded"]:
                    try:
                        result["manifest_path"] = self._project_writer(
                            root, request.sample_name, Path(summary["h5_path"]),
                            {**summary, **result, **getattr(recording, "note_info", {}), "machine_before": recording.machine_before,
                             "machine_after": recording.machine_after})
                    except (OSError, ValueError, KeyError) as exc:
                        result["manifest_warning"] = f"Paired H5 saved; project history unavailable: {exc}"
        # Publish capture completion first so the Faraday prompt is independent of DAT processing.
        self._update(**result, active=False, stage="")
        if self._auto_treatment is not None and result["status"] == "completed" and result.get("manifest_path"):
            job_id = summary["job_id"]

            def report(**fields):
                with self._lock:
                    if self._state.get("job_id") == job_id:
                        self._state.update(fields)

            self._auto_treatment(result["manifest_path"], request.sample_name, report, paired_run_id=job_id)

    def _run_direct(self, api, request, job):
        from contextlib import ExitStack

        from vd2_direct_recording import (
            _machine, _sequence_frames, recording_axes, require_paired_operate, verify_reference_calibration,
        )

        root = Path(request.output_root)
        recording = analysis = kinetics = coordinator = machine = None
        lamp_scope = ExitStack()
        errors, stop_reason, bruit_required = [], "operator_stop", False
        retain_lamp = False
        flash_lamp = getattr(api, "_flash_lamp", None)
        capture_verified = False
        arm_attempted = False
        try:
            if self._stop.is_set():
                return
            coordinator = api.DeviceProxy(api.VD2_COORDINATOR_DEVICE)
            coordinator.set_timeout_millis(30_000)
            if self._stop.is_set():
                return
            state = json.loads(coordinator.GetState())
            require_paired_operate(state)
            ccd = api.DeviceProxy(api.VD2_COORDINATOR_CCD)
            ccd.set_timeout_millis(5_000)
            flash = uses_flash_lamp(state["time_range"])
            if request.photodiode_mode != "off" and (not flash or state.get("dark_checkout")):
                raise ValueError("WaveSurfer capture requires 10 Hz flash illumination")
            lamp = lamp_scope.enter_context(flash_lamp.recording(
                **({"keep_warm": lambda: retain_lamp} if request.guided else {})
            )) if flash and flash_lamp else None
            if request.guided and flash and lamp is None:
                raise ValueError("10 Hz flash-lamp acquisition requires the verified flash-lamp interlock")
            arm_attempted = True
            configuration = json.loads(coordinator.ArmPaired(TRIGGER_SOURCES[request.trigger_source]))
            if uses_flash_lamp(configuration["time_range"]) != flash:
                raise ValueError("The sweep changed lamp mode while preparing the recording")
            axes = recording_axes(configuration)
            verify_reference_calibration(axes, configuration, request.reference_calibration_key)
            machine = _machine(configuration, axes)
            machine["illumination_source"] = "flash" if flash else "continuous"
            wavelengths, calibration_id, columns = axes[1]
            current = machine["streak_control"]["values"]

            def matches(artifact):
                snapshot = (artifact.get("machine_before") or {}).get("direct_tango", {})
                before = snapshot.get("camera", {})
                camera = configuration["camera"]
                if not _dark_matches(api, current, artifact, True) or any(
                    before.get(key) != camera[key] for key in ("model", "serial", "roi")
                ):
                    return False
                if request.guided:
                    old_optics, optics = snapshot.get("optics", {}), configuration["optics"]
                    return all(old_optics.get(key) == optics[key] for key in ("wavelength_nm", "grating"))
                return True

            dark = self._dark_reader(root, request.sample_name, request.reuse_bruit,
                                     None if request.band else request.roi, request.mode == "precision",
                                     self._stop, compatible=matches)
            if dark is None or self._stop.is_set():
                return
            if dark.image.shape != (len(wavelengths), len(axes[2])):
                raise BruitRequired("Bruit geometry differs from the calibrated DCAM image")
            machine.update(spectral_calibration_id=calibration_id, spectral_valid_columns=columns)
            dark = replace(dark, wavelengths=wavelengths, timedelays=axes[2], time_scale="us")
            spectral_reference = None
            if request.band:
                center, half_width = request.band.center_nm, request.band.half_width_nm
                low, high = sorted(float(wavelengths[column]) for column in columns)
                extrapolated = center - half_width < low - 1e-8 or center + half_width > high + 1e-8
                if extrapolated and not request.reference_calibration_key:
                    raise ValueError("Selected wavelength band is outside the measured wavelength span")
                # The lamp ratio is measured by detector column. Allow a confirmed reference
                # on the full CCD while keeping the measured wavelength span in the metadata.
                reference_columns = (0, len(wavelengths) - 1) if extrapolated else columns
                kinetics = _profile_analysis(request, dark, reference_columns)
                if request.reference_calibration_key:
                    first, last = sorted(reference_columns)
                    wave = np.asarray(wavelengths)
                    selected = np.flatnonzero(request.band.columns(wave[first:last + 1])) + first
                    if len(selected) < 4:
                        raise ValueError("Spectral reference needs at least four detector columns")
                    start, stop = request.band.monitor_start, request.band.monitor_rows
                    spectral_reference = {
                        "start": start, "stop": stop, "column_start": int(selected[0]),
                        "column_stop": int(selected[-1]) + 1, "time_start": float(axes[2][start]),
                        "time_stop": float(axes[2][stop]), "time_unit": "us",
                        "wavelength_min_nm": float(np.min(wave[selected])),
                        "wavelength_max_nm": float(np.max(wave[selected])),
                        "wavelength_axis_extrapolated": extrapolated,
                        "calibration_key": request.reference_calibration_key,
                    }
            analysis = PairedAnalysis(dark.image, None if request.band else request.roi, dark.roi_blocks)
            with self._lock:
                self._preview_bruit = dark.image.T
            folder = (root / request.sample_name).resolve()
            if not folder.is_relative_to(root):
                raise ValueError("Sample path is outside the project folder")
            scope = None
            if request.photodiode_mode != "off":
                from vd2_waveforms import Waveforms
                scope = Waveforms(lamp_scope, machine, request.photodiode_mode)
            folder.mkdir(exist_ok=True)
            file = folder / (f"{request.sample_name}.h5" if request.guided else f"Absorption_Base-{job}.h5")
            from DeviceServers.cameras.hamamatsu_streak.spectral_calibration import load_spectral_calibration
            profiles = load_spectral_calibration()
            spectral_profile = next(item for item in profiles.get("profiles", [profiles])
                                    if item["id"] == calibration_id)
            machine["spectral_profile"] = {
                key: spectral_profile[key] for key in ("id", "source", "camera", "kymera", "validation")
                if key in spectral_profile
            }
            machine["spectral_profile"]["h5_dataset"] = "/metadata/spectral_calibration_json"
            recording = PairedRecording(file, dark, asdict(request), machine)
            recording.metadata.create_dataset("spectral_calibration_json", data=json.dumps(spectral_profile))
            recording.metadata.create_dataset("time_calibration_json", data=json.dumps(axes[3]))
            if spectral_reference:
                recording.metadata.attrs["spectral_reference"] = json.dumps(spectral_reference)
                self._update(spectral_reference=spectral_reference)
            warmup_frames = 100 if flash and not (
                request.guided and flash_lamp and flash_lamp.warm_available()
            ) else 0
            self._update(h5_path=str(file), bruit_artifact_id=dark.identity, time_scale=dark.time_scale,
                         status="acquiring", warmup_frames=warmup_frames, warmup_frames_recorded=0,
                         stage="Warming lamp at 10 Hz" if warmup_frames else "Recording 10 Hz pairs")
            if self._stop.is_set():
                return
            if lamp is not None and not configuration.get("dark_checkout", False):
                lamp.enable()
            if scope:
                scope.start(recording, request.photodiode_mode)
            coordinator.FirePaired()
            if json.loads(coordinator.PairedConfiguration()) != configuration:
                raise ValueError("VD2 settings changed after arming the paired acquisition")
            def read_frame(_sequence):
                timestamp, stamp, pixels = next(frames)
                if lamp is not None:
                    lamp.check()
                return pixels.T, stamp, timestamp / 1000
            frames = _sequence_frames(ccd, axes)
            stop_reason = self._read_pairs(ccd, request, recording, analysis, kinetics,
                                           read_frame=read_frame, skip_frames=warmup_frames, scope=scope)
            if scope:
                scope.verify()
            final_configuration = json.loads(coordinator.PairedConfiguration())
            if final_configuration != configuration:
                raise ValueError("VD2 settings changed during paired recording")
            recording.machine_after = _machine(final_configuration, axes)
            recording.machine_after["illumination_source"] = machine["illumination_source"]
            if lamp is not None:
                lamp.check(refresh=True)
            capture_verified = recording.frame_count > 0
        except BruitRequired as exc:
            bruit_required = True
            errors.append(str(exc))
        except Exception as exc:
            errors.append(str(exc))
        finally:
            if request.guided and capture_verified and coordinator is not None:
                try:
                    coordinator.StopPaired()
                except Exception as exc:
                    errors.append(f"Return to 5 Hz unverified: {exc}")
                else:
                    retain_lamp = True
                    coordinator = None
            try:
                lamp_scope.close()
            except Exception as exc:
                errors.append(f"Flash lamp: {exc}")
            if arm_attempted and coordinator is not None:
                try:
                    coordinator.StopPaired()
                except Exception as exc:
                    errors.append(f"Return to 5 Hz unverified: {exc}")
            self._finish(root, request, recording, analysis, kinetics, errors, stop_reason, bruit_required, machine)

    def _publish_kinetics(self, kinetics):
        self._update(**self._profile_status(kinetics))

    @staticmethod
    def _profile_status(analysis):
        def preview(axis_name, axis, values, errors):
            if values is None:
                return None
            index = np.linspace(0, len(axis) - 1, min(256, len(axis)), dtype=int)

            def nullable(data):
                return [float(data[i]) if np.isfinite(data[i]) else None for i in index] if data is not None else None

            return {axis_name: axis[index].tolist(), "od_mod": nullable(values), "se_mod": nullable(errors)}

        status = {"estimate_mod": analysis.estimate_mod, "error_mod": analysis.error_mod,
                  "roi_pairs": analysis.pairs_used,
                  "kinetics": preview("time", analysis.time, analysis.values, analysis.errors)}
        if isinstance(analysis, SpectralPairAnalysis):
            status.update(
                spectrum=preview("wavelength_nm", analysis.wavelengths, analysis.spectrum, analysis.spectrum_errors),
                kinetics_error_mod=analysis.kinetics_error_mod, spectrum_error_mod=analysis.spectrum_error_mod,
                error_reference="fixed_bruit",
            )
        return status

    def _calibrate_sequence(self, api, camera, path, request, machine, dark):
        info = HamamatsuFileOpener().read_critical_info(path)
        if info.number_maps != 2 * request.pair_limit:
            raise ValueError("Incomplete paired sequence; original HIS retained")
        axis, calibration_id, valid_columns = wavelength_calibration(info.header, machine, api.KYMERA_DEVICE)
        after = api._machine_snapshot(camera)
        if (wavelength_calibration(info.header, after, api.KYMERA_DEVICE) != (axis, calibration_id, valid_columns)
                or not np.array_equal(axis, dark.wavelengths)):
            raise ValueError("Paired wavelength calibration changed during acquisition; original HIS retained")
        if info.scaling_yunit != dark.time_scale or not np.array_equal(relative_delays(info.timedelays), dark.timedelays):
            raise ValueError("Sequence time calibration differs from Bruit; record a new Bruit. Original HIS retained")
        embed_his_wavelengths(path, axis, calibration_id=calibration_id,
                              valid_columns=valid_columns, replace_existing=valid_columns is not None, zero_time=True)

    def _archive_sequence(self, path, request, dark, recording, analysis, kinetics):
        expected = 2 * request.pair_limit
        count, description = sequence_header(path)
        if count != expected:
            raise ValueError(f"HIS contains {count} frames, expected {expected}; raw HIS retained")
        if dark.description and camera_geometry(description) != camera_geometry(dark.description):
            raise ValueError("Sequence detector crop differs from Bruit; raw HIS retained")
        previous = first_image = None
        for image, sequence, timestamp in frames(path, count, dark.image.shape):
            valid = math.isfinite(timestamp) and (previous is None or abs(timestamp - previous - 100) <= 5)
            first = sequence % 2 == 0
            role = int(request.first_map_with_electrons == first) if valid else -1
            recording.append(image, sequence, timestamp, role)
            self._update(frames_recorded=recording.frame_count)
            if not valid:
                raise ValueError("10 Hz HIS sequence interrupted; raw HIS retained")
            previous = timestamp
            if first:
                first_image = image
            else:
                pair = (first_image, image) if request.first_map_with_electrons else (image, first_image)
                analysis.add(*pair)
                if kinetics is not None:
                    kinetics.add(*pair)
                self._update(pairs_recorded=(sequence + 1) // 2)

    def _read_pairs(self, camera, request, recording, analysis, kinetics=None, *, read_frame=None, skip_frames=0, scope=None):
        warmup_frames = skip_frames
        previous_sequence = None
        previous_time = None
        first_image = None
        count = 0
        next_preview = 0
        confirmations = 0
        first_met = None
        target = request.target_mod
        deadline = time.monotonic() + FRAME_TIMEOUT_S
        while not self._stop.is_set():
            sequence_request = -1 if previous_sequence is None else previous_sequence + 1
            data = read_frame(sequence_request) if read_frame else camera.command_inout(
                "ReadPairedLiveFrame", sequence_request)
            if not data:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for the next 10 Hz camera frame")
                self._stop.wait(0.025)
                continue
            image, sequence, timestamp = data if read_frame else _raw_frame(json.loads(data), analysis.background.shape)
            is_contiguous = sequence >= 0 and math.isfinite(timestamp) and (
                previous_sequence is None
                or (sequence == previous_sequence + 1 and abs(timestamp - previous_time - 100.0) <= 5.0)
            )
            is_first = recording.frame_count % 2 == 0
            if skip_frames:
                if scope:
                    scope.match(sequence, timestamp, True)
                if not is_contiguous:
                    raise ValueError("10 Hz frame sequence interrupted during lamp warmup")
                previous_sequence, previous_time = sequence, timestamp
                skip_frames -= 1
                if request.guided:
                    self._update(warmup_frames_recorded=warmup_frames - skip_frames)
                if not skip_frames:
                    self._update(stage="Recording 10 Hz pairs")
                continue
            if recording.frame_count == 0:
                self._update(capture_started_at=_utc_now())
            role = int(request.first_map_with_electrons == is_first) if is_contiguous else -1
            recording.append(image, sequence, timestamp, role)
            self._update(frames_recorded=recording.frame_count)
            if scope:
                scope.match(sequence, timestamp, False)
            if not is_contiguous:
                raise ValueError("10 Hz frame sequence interrupted; data retained, confirm the first frame again")
            previous_sequence, previous_time = sequence, timestamp
            current = time.monotonic()
            deadline = current + FRAME_TIMEOUT_S
            if current >= next_preview:
                preview = _preview(image, sequence)
                with self._lock:
                    self._preview = preview
                next_preview = current + 0.4

            if is_first:
                first_image = image
                continue
            absorption, base = (first_image, image) if request.first_map_with_electrons else (image, first_image)
            block_done = analysis.add(absorption, base)
            estimate = analysis
            updates = {"estimate_mod": analysis.estimate_mod, "error_mod": analysis.error_mod,
                       "roi_pairs": analysis.roi_pair_count}
            count += 1
            if kinetics is not None:
                try:
                    block_done = kinetics.add(absorption, base)
                except ValueError:
                    self._update(pairs_recorded=count)
                    raise
                if block_done or (request.method == SPECTRAL_METHOD and count % TRACE_UPDATE_PAIRS == 0):
                    kinetics.calculate()
                    updates = self._profile_status(kinetics)
                else:
                    updates = {}
                estimate = kinetics
            if request.mode == "precision":
                with self._lock:
                    current_target = self._state["target_mod"]
                    if target != current_target or estimate.error_mod is None:
                        target, confirmations, first_met = current_target, 0, None
                    if block_done and estimate.error_mod is not None:
                        if estimate.error_mod > target:
                            confirmations, first_met = 0, None
                        else:
                            first_met = count if first_met is None else first_met
                            # Confirm with a new full 40-pair block when the SE uses both block sizes.
                            if request.method != SPECTRAL_METHOD or count % (2 * BLOCK_PAIRS) == 0:
                                confirmations += 1
                    if request.method == SPECTRAL_METHOD:
                        updates["precision_first_met_pair"] = first_met
                    self._state.update(pairs_recorded=count, **updates)
                    if confirmations >= ERROR_CONFIRMATIONS and not self._stop.is_set():
                        return "precision_reached"
            else:
                self._update(pairs_recorded=count, **updates)
            if request.pair_limit is not None and count >= request.pair_limit:
                return "pair_limit" if request.mode == "precision" else "pair_count_reached"
        return "operator_stop"
