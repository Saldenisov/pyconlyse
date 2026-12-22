"""V0 tango run controller operations."""

from pump_probe_v0_faraday import FARADAY_DAQ, read_closed, set_closed
from pump_probe_v0_processing import trancon_cycle_spectra
from pump_probe_v0_phase import ELECTRON_NEXT_CLASSIFIER, LEGACY_CLASSIFIER
from v0_reference_quality import load_scan_quality_model, scan_reference_quality, validate_quality_filter


def _saved_quality_profile(profile, source):
    saved = source.get("reference_quality") or (source.get("tango_profile") or {}).get("reference_quality")
    return {**profile, "reference_quality": validate_quality_filter(saved)} if saved is not None else profile


def bind(api):
    class V0TangoRun:
        def _current_scan_plan_locked(self):
            return api.build_scan_plan(self._settings, api.MM_PER_PS, api.STAGE_MIN_MM, api.STAGE_MAX_MM)

        def _recover_tango_checkpoint_locked(self, path, profile, timing):
            if not isinstance(path, str) or not path.strip():
                raise ValueError("Select an H5 checkpoint")
            path = api._normalize_data_path(path)
            name = api._data_file_name(path)
            if not api._is_data_path_allowed(path) or not name.lower().endswith((".h5", ".hdf5", ".h5.partial", ".hdf5.partial")):
                raise ValueError("Choose an H5 checkpoint inside the V0 data folder")
            output = api._parent_data_path(path)
            directory = api._native_run_directory(output)
            if directory is None:
                raise ValueError("H5 recovery requires a local or mapped V0 data folder")
            file = (directory / name).resolve()
            if file.parent != directory or not file.is_file():
                raise ValueError("The selected H5 checkpoint is unavailable")
            source = api.V0TangoRunWriter.inspect_checkpoint(
                file, mm_per_ps=api.MM_PER_PS,
                stage_min_mm=api.STAGE_MIN_MM, stage_max_mm=api.STAGE_MAX_MM,
            )
            timing_sha = api.hashlib.sha256(api.json.dumps(
                timing, sort_keys=True, separators=(",", ":"), allow_nan=False,
            ).encode("utf-8")).hexdigest()
            if source["hardware_config"] != self._hardware_config:
                raise ValueError("The H5 checkpoint uses a different V0 hardware configuration")
            profile = _saved_quality_profile(profile, source)
            if (source["dg645_sha256"] != timing_sha
                    or source["profile_fingerprint"] != api.V0TangoRunWriter.profile_fingerprint({"tango_profile": profile})):
                raise ValueError("The H5 checkpoint uses different DG645 timing or an incompatible Andor profile")
            return {**source, "output_dir": output}

        def _checkpoint_sha256(self, path):
            with api.Path(path).open("rb") as source:
                return api.hashlib.file_digest(source, "sha256").hexdigest()

        def _resume_available_locked(self):
            source = self._resume_source
            if source is None:
                return False
            if self._tango_stop_event is not None:
                return False
            try:
                matches = (source["plan"].fingerprint == self._current_scan_plan_locked().fingerprint
                        and source["wavelengths"] == tuple(self._wavelengths)
                        and source["hardware_config"] == self._hardware_config)
                if not matches:
                    return False
                if self._control_mode_locked() == "tango":
                    profile = source["tango_profile"] if source.get("diagnostic_dark") else self._load_tango_profile_locked()
                    profile = _saved_quality_profile(profile, source)
                    timing = api._load_dg645_recall_config(self._hardware_config["dg645_recall_config"])
                    timing_sha = api.hashlib.sha256(api.json.dumps(timing, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
                    return (source.get("mode") == "tango"
                            and source.get("dg645_sha256") == timing_sha
                            and source.get("profile_fingerprint") == api.V0TangoRunWriter.profile_fingerprint({"tango_profile": profile}))
                return source.get("mode", "emulator") == "emulator"
            except (ValueError, OSError):
                return False

        def _load_tango_profile_locked(self):
            path = api.os.environ.get("PYCONLYSE_V0_TANGO_PROFILE") or str(
                api.Path(__file__).resolve().parents[1] / "pump_probe" / "config" / "v0_tango_raw_profile.json")
            return api.load_profile(path)

        def prepare_tango_run(self, payload, *, require_commissioned=True):
            """Compute exact approval content without constructing any device proxy."""
            with self._lock:
                if self._run_writer is not None or not self._tango_done_event.is_set():
                    raise RuntimeError("Wait for the active run and its device cleanup to finish")
                if self._tango_cleanup_errors:
                    raise RuntimeError("Previous Tango cleanup is unresolved; recover retained RAW/device state before restarting acquisition")
                if self._control_mode_locked() != "tango":
                    raise ValueError("Select Tango mode before preparing a Tango run")
                action = payload.get("run_action", "new")
                if action not in {"new", "continue", "overwrite"}:
                    raise ValueError("Tango start action must be new, continue, or overwrite")
                profile = api.diagnostic_profile(self, payload, self._load_tango_profile_locked())
                if "reference_quality" in payload:
                    if action == "continue" or profile.get("diagnostic_dark"):
                        raise ValueError("Set the reference quality threshold on a new illuminated scan")
                    profile = {**profile, "reference_quality": validate_quality_filter(payload["reference_quality"])}
                if require_commissioned and not profile.get("diagnostic_dark") and profile.get("commissioned") is not True:
                    raise api.TangoProfileNotCommissioned("Tango RAW profile is not commissioned: verify BG_level for the Andor ROI/readout and set commissioned=true in the server profile")
                if profile.get("diagnostic_dark") and self._hardware_config.get("dg645_preflight_policy") != "verify_only":
                    raise ValueError("Dark checkout requires prepared DG645 timing in verify_only mode; generator settings are retained")
                path = payload.get("resume_path")
                if "resume_path" in payload and (action != "continue" or not path):
                    raise ValueError("An H5 checkpoint can only be used to continue a run")
                if path and profile.get("diagnostic_dark"):
                    raise ValueError("H5 recovery requires the regular Tango acquisition mode")
                recall = api._load_dg645_recall_config(self._hardware_config["dg645_recall_config"])
                checkpoint = None
                source = None
                scan = self._current_scan_plan_locked() if not path else None
                if action == "continue":
                    if path:
                        source = self._recover_tango_checkpoint_locked(path, profile, recall)
                        scan = source["plan"]
                    else:
                        if not self._resume_available_locked():
                            raise ValueError("No incomplete Tango run matches the current profile and scan plan")
                        source = self._resume_source
                    profile = _saved_quality_profile(profile, source)
                    checkpoint = {"run_id": source["run_id"], "source_sha256": self._checkpoint_sha256(source["h5_path"]),
                                  "frame_counts": list(source["frame_counts"]),
                                  "next_point_index": source["next_point_index"],
                                  "next_shot_index": source["next_shot_index"],
                                  "camera_config_fingerprint": source["camera_config_fingerprint"]}
                output = source["output_dir"] if path else str(
                    payload.get("save_path") or (self._run_output_dir if action == "continue" else "")
                ).strip()
                if not output:
                    raise ValueError("Choose a data folder before preparing a Tango run")
                output = api._normalize_data_path(output)
                if not api._is_data_path_allowed(output):
                    raise ValueError("Run output path is outside pump-probe data root")
                sample_name = source["sample_name"] if path else payload.get("sample_name") or self._run_sample_name
                output_context = {"output_dir": output, "sample_name": str(sample_name or "").strip()}
                if profile.get("reference_quality"):
                    load_scan_quality_model()
                calibration = {}
                if "real_zero_session" in payload:
                    calibration["real_zero_session"] = api.validate_water_calibration_pass(
                        payload["real_zero_session"], output, output_context["sample_name"], scan, action, profile,
                    )
                return api.build_tango_plan(scan, dict(self._hardware_config), profile, recall,
                                        run_action=action, checkpoint=checkpoint, output_context=output_context,
                                        **calibration)

        def _start_tango_run_locked(self, payload, plan):
            if self.prepare_tango_run(payload).fingerprint != plan.fingerprint:
                raise ValueError("Tango run configuration changed after plan authorization")
            continuing = payload.get("run_action", "new") == "continue"
            path = payload.get("resume_path")
            source = self._resume_source if continuing else None
            if path:
                source = self._recover_tango_checkpoint_locked(path, plan.profile, plan.dg645_recall)
                self._settings = source["settings"]
            output_context = plan.to_dict()["output_context"]
            self._run_output_dir = output_context["output_dir"]
            self._run_sample_name = output_context["sample_name"]
            self._tango_run_plan = plan
            self._scan_plan = plan.scan_plan
            self._tango_stop_event = api.threading.Event()
            self._tango_done_event.clear()
            self._tango_stop_status = "stopped"
            self._tango_order_id = None
            self._tango_rejected_cycles = 0
            self._tango_quality_rejected_cycles = 0
            self._tango_cleanup_errors = []
            self._tango_camera_fingerprint = None
            self._tango_reset_requested = False
            self._run_raw_groups = api.TRANCON_GROUPS
            self._run_status = "preparing"
            self._run_error = ""
            self._run_artifacts = {}
            self._running = True
            self._real_time = False
            self._andor_order = None
            if not continuing:
                self._resume_source = None
                self._delays = list(plan.scan_plan.delays)
                self._heatmap = [[None for _ in self._wavelengths] for _ in self._delays]
                self._live_od = [None for _ in self._wavelengths]
                self._current_index = self._pulses_at_point = self._total_pulses = self._spectrometer_frames = 0
            context = {
                "id": api.uuid.uuid4().hex, "plan": plan, "stop": self._tango_stop_event,
                "checkpoint": dict(source) if continuing else None,
                "settings": api.json.loads(api.json.dumps(self._settings)), "sample_name": self._run_sample_name,
                "conditions": {"faraday_reported_closed": self._faraday_closed,
                               "sample_stage": {"positionMm": self._sample_position_mm,
                                                "targetMm": self._sample_set_position_mm}},
                "done": self._tango_done_event,
            }
            self._tango_context_id = context["id"]
            self._run_thread = api.threading.Thread(target=self._run_tango_loop, args=(context,),
                                                name="v0-tango-" + context["id"], daemon=True)
            self._run_thread.start()

        def _request_tango_stop_locked(self, status="stopped"):
            self._running = False
            self._real_time = False
            self._andor_order = None
            if status == "aborted" or self._tango_stop_status != "aborted":
                self._tango_stop_status = status
            self._run_status = "stopping"
            self._tango_stop_event.set()

        def wait_for_tango_cleanup(self, timeout=15.0):
            if not self._tango_done_event.wait(timeout):
                raise RuntimeError("Tango acquisition has not stopped; device power must remain on")
            if self._tango_cleanup_errors:
                raise RuntimeError("Tango acquisition cleanup failed: " + "; ".join(self._tango_cleanup_errors))

        def _run_tango_loop(self, context):
            plan, stop = context["plan"], context["stop"]
            identity = context["id"]
            writer = None
            faraday = None
            initial_faraday_closed = None
            status, error = "completed", ""

            def current():
                return self._tango_context_id == identity and self._tango_stop_event is stop

            def on_motion(position, target, moving):
                with self._lock:
                    if current():
                        self._position_mm, self._set_position_mm = position, target

            def on_order(order):
                with self._lock:
                    if current():
                        self._tango_order_id = order

            adapter = api.TangoRawAdapter(plan, api._tango_proxy, stop, on_motion=on_motion, on_order=on_order)
            try:
                frozen_plan = plan.to_dict()
                quality = plan.profile.get("reference_quality")
                classifier = plan.profile.get("classifier_version", LEGACY_CLASSIFIER)
                quality_options = {"classifier_version": classifier} if classifier == ELECTRON_NEXT_CLASSIFIER else {}
                quality_model = load_scan_quality_model() if quality else None
                quality_budget = frozen_plan.get("quality_rejection_budget", 0)
                h5_directory = api._native_run_directory(frozen_plan["output_context"]["output_dir"])
                checkpoint = context["checkpoint"]
                if checkpoint:
                    expected_hash = frozen_plan["checkpoint"]["source_sha256"]
                    if self._checkpoint_sha256(checkpoint["h5_path"]) != expected_hash:
                        raise ValueError("RAW checkpoint changed after authorization")
                wavelengths = adapter.open()
                quality_axis = wavelengths.tolist() if quality else None
                if quality and (min(quality_axis) > quality_model[1][0] or max(quality_axis) < quality_model[1][-1]):
                    raise ValueError("Andor wavelengths do not cover the XGBoost calibration band")
                if checkpoint and adapter.capabilities["config_fingerprint"] != frozen_plan["checkpoint"]["camera_config_fingerprint"]:
                    raise ValueError("Andor readout configuration differs from the stopped RAW checkpoint")
                with self._lock:
                    if current():
                        self._tango_camera_fingerprint = adapter.capabilities["config_fingerprint"]
                if stop.is_set():
                    raise api.AcquisitionCancelled("Acquisition cancelled during preparation")
                if frozen_plan.get("real_zero_session"):
                    band = api.np.asarray(wavelengths)
                    if api.np.count_nonzero((band >= 640) & (band <= 660)) < 3:
                        raise ValueError("The Andor wavelength axis must cover 640–660 nm for Real Zero")
                    faraday = api._tango_proxy(FARADAY_DAQ, timeout_ms=3000)
                    initial_faraday_closed = read_closed(faraday)
                    if stop.is_set():
                        raise api.AcquisitionCancelled("Water calibration cancelled before opening Faraday")
                    set_closed(faraday, False)
                    with self._lock:
                        self._faraday_closed = False
                    context["conditions"].update(faraday_reported_closed=False, faraday_verified_open=True)
                config = {"experiment": "V0 DirectLine pump-probe", "mode": "tango",
                          "settings": context["settings"], "sample_name": context["sample_name"],
                          "hardware_config": plan.hardware_config, "tango_profile": plan.profile,
                          "tango_run_plan": frozen_plan, "raw_groups": list(api.TRANCON_GROUPS),
                          "run_conditions": {**context.get("conditions", {}),
                                             "andor": adapter.capabilities.get("configuration", {})},
                          "dg645_timing": {"plan": frozen_plan["dg645"],
                                           "readback": getattr(adapter, "timing_readbacks", {}),
                                           "restore": plan.dg645_recall.get("restore", {})}}
                if checkpoint:
                    writer = api.V0TangoRunWriter.resume_from(checkpoint["h5_path"], config,
                             expected_plan=plan.scan_plan, expected_wavelengths=wavelengths,
                             h5_directory=h5_directory)
                else:
                    writer = api.V0TangoRunWriter(wavelengths, plan.scan_plan.delays, plan.scan_plan.positions,
                                             plan.scan_plan.shots_per_point, config, plan=plan.scan_plan,
                                             h5_directory=h5_directory)
                with self._lock:
                    if not current() or stop.is_set():
                        raise api.AcquisitionCancelled("Acquisition cancelled before the first point")
                    self._run_writer = writer
                    self._resume_source = None
                    self._wavelengths = wavelengths.tolist()
                    self._delays = list(plan.scan_plan.delays)
                    counts = writer.artifacts()["frame_counts"]
                    self._heatmap = [[float(v) if api.np.isfinite(v) else None for v in writer.od_for_delay(i)] for i in range(len(counts))]
                    self._total_pulses = sum(counts)
                    self._spectrometer_frames = 3 * sum(counts)
                    self._run_status = "running"
                for point, target in enumerate(plan.scan_plan.positions):
                    acquired = writer.artifacts()["frame_counts"][point]
                    if acquired == plan.scan_plan.shots_per_point:
                        continue
                    with self._lock:
                        if not current() or stop.is_set():
                            raise api.AcquisitionCancelled("Acquisition cancelled before point motion")
                        self._current_index, self._pulses_at_point = point, acquired
                    readback = adapter.move_to(point)
                    if faraday is not None and read_closed(faraday):
                        raise RuntimeError("Faraday closed during water calibration")
                    rejected = 0
                    quality_rejected = 0
                    while acquired < plan.scan_plan.shots_per_point:
                        # Similarity uses the minimum over the supplied batch. The
                        # source requests all remaining cycles, not singleton shots.
                        batch = adapter.acquire_batch(writer.run_id, point, plan.scan_plan.shots_per_point - acquired)
                        batch_quality_rejected = 0
                        for exc in batch.rejected:
                            writer.record_rejected_transport(exc.packet, exc.metadata, str(exc))
                            rejected += 1
                        if batch.cycles:
                            admission = api.apply_detector_filters(api.np.stack([c.frames for c in batch.cycles]), plan.profile)
                            selected = set(admission["accepted_indices"])
                            for index, cycle in enumerate(batch.cycles):
                                metadata = {**cycle.metadata, "detector_filters": admission["details"],
                                            "filter_source_index": index, "filter_reasons": admission["reasons"][index]}
                                if index not in selected:
                                    writer.record_rejected_transport(cycle.packet, metadata,
                                                                     "; ".join(admission["reasons"][index]))
                                    rejected += 1
                                    continue
                                if quality:
                                    result = scan_reference_quality(quality_axis, cycle.frames, quality_model,
                                                                    quality["max_mod"], **quality_options)
                                    metadata["reference_quality"] = result
                                    if not result["accepted"]:
                                        writer.record_rejected_transport(cycle.packet, metadata, result["reason"])
                                        batch_quality_rejected += 1
                                        continue
                                with self._lock:
                                    cancelled = not current() or stop.is_set()
                                    if cancelled:
                                        writer.record_rejected_transport(batch.packet,
                                            {"source_envelope": batch.envelope, "source_order_id": batch.envelope["order_id"],
                                             "first_uncommitted_cycle": cycle.metadata["packet_cycle_index"]},
                                            "Cancelled before remaining RAW commits; entire source packet retained")
                                    else:
                                        row = writer.record_tango_cycle(point, cycle.frames, target, readback,
                                                                       cycle.packet, metadata)
                                        acquired += 1
                                        self._pulses_at_point = acquired
                                        self._total_pulses += 1
                                        self._spectrometer_frames += 3
                                        self._live_od, self._heatmap[point] = row, row
                                        self._last_spectra = {**trancon_cycle_spectra(cycle.frames), "phase_classifier_version": classifier}
                                if cancelled:
                                    writer.flush_transport()
                                    adapter.acknowledge_cycle()
                                    raise api.AcquisitionCancelled("Acquisition cancelled before RAW commit")
                        # Camera release follows durable RAW/journal flushes.
                        writer.flush_transport()
                        adapter.acknowledge_cycle()
                        quality_rejected += batch_quality_rejected
                        with self._lock:
                            if current():
                                self._tango_rejected_cycles += len(batch.rejected) + (len(admission["rejected_indices"]) if batch.cycles else 0)
                                self._tango_quality_rejected_cycles += batch_quality_rejected
                        if quality_rejected > quality_budget and acquired < plan.scan_plan.shots_per_point:
                            raise RuntimeError(f"Reference quality rejected {quality_rejected} cycles at point {point + 1}; check the light or increase the {quality['max_mod']:g} mOD limit")
                        if rejected > plan.profile["max_rejected_cycles"]:
                            raise RuntimeError("Detector rejection budget exceeded; check background and detector filter profile")
                        if stop.is_set():
                            raise api.AcquisitionCancelled("Acquisition cancelled after RAW commit")
            except api.AcquisitionCancelled:
                status = self._tango_stop_status
            except api.TangoPacketError as exc:
                status, error = "fault", str(exc)
                if writer is not None:
                    try:
                        writer.record_rejected_transport(exc.packet, exc.metadata, str(exc))
                        writer.flush_transport()
                        adapter.acknowledge_cycle()
                    except Exception as journal_error:
                        error += "; RAW journal: " + str(journal_error)
            except Exception as exc:
                status, error = "fault", str(exc)
            finally:
                if initial_faraday_closed is not None:
                    try:
                        set_closed(faraday, initial_faraday_closed)
                        with self._lock:
                            self._faraday_closed = initial_faraday_closed
                    except Exception as cleanup_error:
                        adapter.cleanup_errors.append("Faraday restoration unverified: " + str(cleanup_error))
                try:
                    partial = adapter.close()
                    if partial is not None:
                        if writer is None:
                            raise RuntimeError("Unjournaled camera packet retained in device server")
                        writer.record_rejected_transport(*partial, "Incomplete order retained during cleanup")
                        writer.flush_transport()
                        adapter.acknowledge_cycle()
                except Exception as cleanup_error:
                    adapter.cleanup_errors.append("RAW cleanup/journal: " + str(cleanup_error))
                try:
                    if adapter.cleanup_errors:
                        status = "fault"
                        error = "; ".join(filter(None, [error, *adapter.cleanup_errors]))
                    with self._lock:
                        if current():
                            self._tango_cleanup_errors = list(adapter.cleanup_errors)
                            if writer is not None:
                                self._run_writer = writer
                                self._finalize_run_locked(status, error)
                            else:
                                self._running = False
                                self._run_status, self._run_error = status, error
                                self._record_run_activity_locked()
                            if self._tango_reset_requested and status != "fault" and self._run_status != "fault":
                                self._reset_locked()
                                self._run_status, self._run_error = "idle", ""
                                self._resume_source = None
                                self._scan_plan = None
                            self._tango_stop_event = None
                            self._tango_order_id = adapter.pending_order
                        elif writer is not None and not writer._closed:
                            writer.finalize("aborted", "Run context was replaced")
                finally:
                    context["done"].set()

    return V0TangoRun
