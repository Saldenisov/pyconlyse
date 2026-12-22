"""Treatment queue and VD2 manifest endpoints."""

import numpy as np
from treatment_spectral_od import recorded_paired_reference


def _selection_id(sample):
    return sample.get("selection_id", sample["name"])


def bind(api):
    """Use the owning API module for shared state and dependencies."""
    def _vd2_manifest_plan(payload):
        if api.h5py is None:
            raise ValueError("VD2 manifest treatment requires H5 support")
        path = api._ensure_within_allowed_root(str(payload.get("manifest_path") or ""))
        if api.is_smb_path(path):
            raise ValueError("Open the VD2 manifest through its local project folder")
        plan = api.inspect_project(path, allowed=api._ensure_readable_treatment_file, include_results=True,
                                   include_paired=True)
        # All axes must agree before any queued cleaning or DAT output is created.
        for sample in plan["samples"]:
            if not sample["ready"]:
                continue
            try:
                axes = None
                for role, source in sample["inputs"].items():
                    with api.h5py.File(source, "r") as handle:
                        meta = handle["metadata"].attrs
                        if meta.get("phase") != ("PAIRED" if role == "ABS+BASE" else role):
                            raise ValueError(f"H5 phase does not match manifest role {role}")
                        current = (handle["wavelengths"][:], handle["timedelays"][:])
                        if role == "ABS+BASE":
                            roles = handle["beam_on"][:]
                            if (roles.shape != (len(handle["raw_data"]),)
                                    or not np.isin(roles, [0, 1]).all()
                                    or not ((roles == 0).any() and (roles == 1).any())):
                                raise ValueError("Paired H5 must contain labelled ABS and BASE frames")
                            reference = recorded_paired_reference(meta, len(current[1]), len(current[0]))
                            if reference:
                                sample["recorded_reference"] = {**reference, "source": source}
                    if axes is not None and any(not np.array_equal(a, b) for a, b in zip(axes, current)):
                        raise ValueError("Bruit/Base/Absorption axes differ; acquire compatible inputs")
                    axes = current
            except (OSError, KeyError, ValueError) as exc:
                sample.update(ready=False, error=str(exc))
        return {**plan, "project_folder": str(api.Path(plan["manifest_path"]).parent)}


    def preview_vd2_manifest():
        session_id = api._current_session_id()
        try:
            plan = api._vd2_manifest_plan(api.request.get_json(silent=True) or {})
            return api._json_response({"success": True, "manifest": plan}, session_id)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return api._error(str(exc), session_id)


    def preview_vd2_manifest_abs():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        try:
            path = api._ensure_within_allowed_root(str(payload.get("manifest_path") or ""))
            if api.is_smb_path(path):
                raise ValueError("Open the VD2 manifest through its local project folder")
            plan = api.inspect_project(path, allowed=api._ensure_readable_treatment_file, verify_files=False,
                                       include_paired=True)
            sample = next((item for item in plan["samples"] if _selection_id(item) == payload.get("sample")), None)
            if not sample or not sample["ready"]:
                raise ValueError("Select a completed sample with ABS data")
            role = "ABS+BASE" if sample.get("paired") else "ABS"
            source = sample["inputs"][role]
            map_index = 0
            if sample.get("paired"):
                with api.h5py.File(source, "r") as handle:
                    absorption = np.flatnonzero(handle["beam_on"][:] == 1)
                    if not len(absorption):
                        raise ValueError("Paired H5 has no labelled ABS frame")
                    map_index = int(absorption[0])
            selection = api.treatment_service.get_selection_view(
                {"active_data_type": role, "paths": {role: source}, "map_index": map_index}
            )
            return api._json_response({"success": True, "selection": selection}, session_id)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return api._error(str(exc), session_id)


    def queue_vd2_manifest():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        try:
            plan = api._vd2_manifest_plan(payload)
            calc_mode = payload.get("calc_mode", api.SPECTRAL_SUM)
            if calc_mode not in ("averaged", "paired_spectral", "photodiode_2d", *api.SPECTRAL_MODES):
                raise ValueError("Unsupported VD2 manifest calculation mode")
            references = payload.get("spectral_references", {})
            if not isinstance(references, dict):
                raise ValueError("Reference windows must be keyed by sample name")
            mode = payload.get("mode")
            if mode not in (None, "all", "new"):
                raise ValueError("Calculation mode must be all or new")
            clean = payload.get("clean", True)
            if not isinstance(clean, bool):
                raise ValueError("clean must be a boolean")
            for key in ("angle_threshold", "surface_threshold"):
                value = float(payload.get(key, 1.0))
                if not api.math.isfinite(value) or value <= 0:
                    raise ValueError("Cleaning thresholds must be finite and positive")
            selected = payload.get("samples")
            if not isinstance(selected, list) or not selected or len(selected) > 100 or len(set(selected)) != len(selected):
                raise ValueError("Select 1–100 distinct manifest samples")
            by_name = {_selection_id(sample): sample for sample in plan["samples"]}
            recipes = []
            skipped = []
            for name in selected:
                sample = by_name.get(name)
                if not sample or not sample["ready"]:
                    raise ValueError(f"Sample is incomplete or changed: {name}")
                paired = bool(sample.get("paired"))
                if calc_mode in ("paired_spectral", "photodiode_2d") and not paired:
                    raise ValueError("This correction requires paired VD2 H5")
                results = sample.get("result_paths", {})
                # Untagged historical 5 Hz treatments retain their original skip behavior.
                result_path = results.get(calc_mode) or (None if paired else results.get(""))
                if mode == "new" and result_path:
                    skipped.append(name)
                    continue
                role = "ABS+BASE" if paired else "ABS"
                folder = str(api.Path(sample["inputs"][role]).parent)
                save_folder = plan["project_folder"] if mode else folder
                state = api._default_state()
                file_stem = (f"{sample['name']} - 10Hz-{sample['run_id'][:8]} - {calc_mode}"
                             if paired else name)
                state.update(exp_type="HIS+NOISE" if paired else "ABS+BASE+NOISE", calc_mode=calc_mode,
                             selected_data_type=role, first_map_with_electrons=sample.get("first_map_with_electrons", True),
                             paths=sample["inputs"], path_sources=sample["inputs"], folder_path=folder,
                             save_folder=save_folder, save_file_name=f"{file_stem}.dat", selection={})
                if calc_mode in (*api.SPECTRAL_MODES, "paired_spectral", "photodiode_2d"):
                    state["spectral_reference"] = api._checked_spectral_reference(
                        references.get(name, sample.get("recorded_reference")), state,
                    )
                clean_recipe = clean and not paired
                recipe = api._queue_recipe(session_id, {
                    "profile": "VD2", "label": sample.get("label", name), "allow_overwrite": False,
                    "cleaning": {"enabled": clean_recipe, "state": "pending" if clean_recipe else "not_requested", "data_types": ["ABS", "BASE", "NOISE"] if clean_recipe else [],
                                 "angle_threshold": payload.get("angle_threshold", 1.0),
                                 "surface_threshold": payload.get("surface_threshold", 1.0)},
                }, session_state=state)
                recipe["provenance"]["vd2_project"] = {
                    "manifest_path": plan["manifest_path"], "project_id": plan["project_id"],
                    "sample": sample["name"], "bruit_reference": sample["bruit_reference"],
                    "bruit_sample": sample["bruit_sample"], "bruit_reused": sample["bruit_reused"],
                    "artifact_ids": sample["artifact_ids"], "calc_mode": calc_mode,
                }
                if paired:
                    recipe["provenance"]["vd2_project"].update(paired_run_id=sample["run_id"])
                for role, identity in sample["fingerprints"].items():
                    recipe["inputs"][role]["fingerprint"]["sha256"] = identity["sha256"]
                recipes.append(recipe)
            # Validate every selected sample before enqueuing any of them. Private
            # snapshots leave the operator's currently open treatment unchanged.
            jobs = api.treatment_queue_store.enqueue_batch(session_id, recipes) if recipes else []
            started = bool(jobs) and api.treatment_queue_store.start(session_id, api._execute_treatment_queue_job)
            return api._json_response({"success": True, "queue_jobs": jobs, "started": started,
                                   "skipped_samples": skipped,
                                   "queue": api.treatment_queue_store.snapshot(session_id)}, session_id)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            return api._error(str(exc), session_id)


    def get_treatment_queue():
        session_id = api._current_session_id()
        return api._json_response(
            {"queue": api.treatment_queue_store.snapshot(session_id), "success": True},
            session_id,
        )


    def enqueue_treatment_queue_job():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        try:
            recipe = api._queue_recipe(session_id, payload)
            job = api.treatment_queue_store.enqueue(session_id, recipe)
            started = api.treatment_queue_store.start(
                session_id,
                api._execute_treatment_queue_job,
            )
        except (ValueError, OSError) as exc:
            return api._error(str(exc), session_id)
        return api._json_response(
            {
                "queue_job": job,
                "queue": api.treatment_queue_store.snapshot(session_id),
                "started": started,
                "success": True,
            },
            session_id,
        )


    def enqueue_standard_folder_queue_job():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        try:
            if "folder_paths" in payload:
                paths = payload["folder_paths"]
                if (not isinstance(paths, list) or not 1 <= len(paths) <= 100
                        or any(not isinstance(path, str) or not path.strip() for path in paths)):
                    raise ValueError("Select 1–100 measurement folders")
                recipes = [api._queue_standard_folder_recipe(session_id, {**payload, "folder_path": path}) for path in paths]
                if len({api._normalize_path(recipe["folder_set"]["folder_path"]) for recipe in recipes}) != len(recipes):
                    raise ValueError("Select distinct measurement folders")
            else:
                recipes = [api._queue_standard_folder_recipe(session_id, payload)]
            jobs = api.treatment_queue_store.enqueue_batch(session_id, recipes)
            recipe = recipes[0]
            current = api.session_store.snapshot(session_id)
            selected_folder = str(current.get("folder_path") or "")
            current_save_folder = str(current.get("save_folder") or "")
            save_folder = str(recipe["save_target"]["save_folder"])
            if (
                selected_folder
                and api._normalize_path(selected_folder) == api._normalize_path(current_save_folder)
                and api._normalize_path(selected_folder) != api._normalize_path(save_folder)
            ):
                api.session_store.set_browsing_folder(session_id, save_folder)
            # Reflect the clicked measurement's name immediately while retaining
            # the parent selected in the file browser as the save folder.
            session = api.session_store.update_config(session_id, dict(recipe["save_target"]))
            started = api.treatment_queue_store.start(
                session_id,
                api._execute_treatment_queue_job,
            )
        except (ValueError, OSError) as exc:
            return api._error(str(exc), session_id)
        return api._json_response(
            {
                "queue_job": jobs[0],
                "queue_jobs": jobs,
                "queue": api.treatment_queue_store.snapshot(session_id),
                "session": session,
                "started": started,
                "success": True,
            },
            session_id,
        )


    def run_treatment_queue():
        session_id = api._current_session_id()
        started = api.treatment_queue_store.start(session_id, api._execute_treatment_queue_job)
        queue = api.treatment_queue_store.snapshot(session_id)
        return api._json_response(
            {
                "queue": queue,
                "started": started,
                "success": True,
            },
            session_id,
        )


    def remove_treatment_queue_job(job_id: str):
        session_id = api._current_session_id()
        try:
            removed = api.treatment_queue_store.remove_queued(session_id, str(job_id))
        except KeyError:
            return api._error("Queue job not found", session_id, 404)
        except RuntimeError as exc:
            return api._error(str(exc), session_id, 409)
        return api._json_response(
            {
                "removed": removed,
                "queue": api.treatment_queue_store.snapshot(session_id),
                "success": True,
            },
            session_id,
        )

    api._vd2_manifest_plan = _vd2_manifest_plan
    api.preview_vd2_manifest = preview_vd2_manifest
    api.preview_vd2_manifest_abs = preview_vd2_manifest_abs
    api.queue_vd2_manifest = queue_vd2_manifest
    api.get_treatment_queue = get_treatment_queue
    api.enqueue_treatment_queue_job = enqueue_treatment_queue_job
    api.enqueue_standard_folder_queue_job = enqueue_standard_folder_queue_job
    api.run_treatment_queue = run_treatment_queue
    api.remove_treatment_queue_job = remove_treatment_queue_job
