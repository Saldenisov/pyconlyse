"""Treatment file listing, preview, selection and path assignment."""

from treatment_preview_ranges import parse_locked_ranges


def bind(api):
    """Use the owning API module for shared state and dependencies."""
    def set_session_path():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        data_type = payload.get("data_type")
        file_path = payload.get("file_path")
        if not data_type or not file_path:
            return api._error("data_type and file_path are required", session_id)

        try:
            api.session_store.set_data_path(
                session_id,
                str(data_type),
                str(file_path),
                source_path=str(file_path),
            )
            api.treatment_service.reset_runtime(session_id)
        except ValueError as exc:
            return api._error(str(exc), session_id)

        return api._json_response(api._session_payload(session_id), session_id)


    def cache_and_set_session_path():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        data_type = payload.get("data_type")
        file_path = payload.get("file_path")
        if not data_type or not file_path:
            return api._error("data_type and file_path are required", session_id)

        try:
            source_path = api._ensure_within_allowed_root(str(file_path))
            cached = api._cache_assignable_source(source_path)
            api.session_store.set_data_path(
                session_id,
                str(data_type),
                str(cached["cached_path"]),
                source_path=str(cached["source_path"]),
            )
            api.treatment_service.reset_runtime(session_id)
        except (ValueError, OSError) as exc:
            return api._error(str(exc), session_id)

        response_payload = api._session_payload(session_id)
        response_payload["cached_file"] = cached
        return api._json_response(response_payload, session_id)


    def compress_and_set_session_path():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        data_type = payload.get("data_type")
        file_path = payload.get("file_path")
        if not data_type or not file_path:
            return api._error("data_type and file_path are required", session_id)

        try:
            source_path = api._ensure_within_allowed_root(str(file_path))
            conversion = api._convert_source_to_h5(source_path)
            output_path = str(conversion["output_path"])
            cached = api._cache_assignable_source(output_path)
            api.session_store.set_data_path(
                session_id,
                str(data_type),
                str(cached["cached_path"]),
                source_path=str(cached["source_path"]),
            )
            api.treatment_service.reset_runtime(session_id)
        except (ValueError, OSError) as exc:
            return api._error(str(exc), session_id)

        response_payload = api._session_payload(session_id)
        response_payload["cached_file"] = cached
        response_payload["conversion"] = conversion
        return api._json_response(response_payload, session_id)


    def list_files():
        session_id = api._current_session_id()
        folder = api.request.args.get("folder") or api.session_store.snapshot(session_id).get("folder_path")
        if not folder:
            return api._json_response(
                {"folder": "", "folders": [], "files": [], "success": True},
                session_id,
            )

        try:
            normalized = api._ensure_within_allowed_root(folder)
        except ValueError as exc:
            return api._error(str(exc), session_id, 403)

        try:
            folder_exists = api._folder_exists(normalized)
        except ValueError as exc:
            return api._error(str(exc), session_id)
        if not folder_exists:
            return api._error("Folder does not exist", session_id, 404)

        folders: api.List[api.Dict[str, str]] = []
        files: api.List[api.Dict[str, object]] = []
        try:
            mapped_folder = api._mapped_smb_local_dir(normalized) if api.is_smb_path(normalized) else None
            if mapped_folder:
                with api.os.scandir(mapped_folder) as entries:
                    for entry in entries:
                        mapped_path = api.smb_join(normalized, entry.name)
                        if entry.is_dir():
                            folders.append({"name": entry.name, "path": mapped_path})
                        elif entry.is_file():
                            suffix = api.os.path.splitext(entry.name)[1].lower()
                            files.append(
                                {
                                    "name": entry.name,
                                    "path": mapped_path,
                                    "suffix": suffix,
                                    "size_bytes": int(entry.stat().st_size),
                                    "supported": suffix in api.treatment_service.supported_suffixes,
                                }
                            )
            elif api.is_smb_path(normalized):
                entries = api.smb_listdir(normalized)
                for entry in entries:
                    if entry["is_dir"]:
                        folders.append({"name": entry["name"], "path": entry["path"]})
                    elif entry["is_file"]:
                        suffix = api.smb_suffix(str(entry["path"]))
                        files.append(
                            {
                                "name": entry["name"],
                                "path": entry["path"],
                                "suffix": suffix,
                                "size_bytes": int(entry.get("size_bytes") or 0),
                                "supported": suffix in api.treatment_service.supported_suffixes,
                            }
                        )
            else:
                with api.os.scandir(normalized) as entries:
                    for entry in entries:
                        if entry.is_dir():
                            folders.append({"name": entry.name, "path": entry.path})
                        elif entry.is_file():
                            suffix = api.os.path.splitext(entry.name)[1].lower()
                            files.append(
                                {
                                    "name": entry.name,
                                    "path": entry.path,
                                    "suffix": suffix,
                                    "size_bytes": int(entry.stat().st_size),
                                    "supported": suffix in api.treatment_service.supported_suffixes,
                                }
                            )
        except ValueError as exc:
            return api._error(str(exc), session_id)

        if not api.is_smb_path(normalized):
            from treatment_dat_sources import annotate_results
            annotate_results(normalized, files, api._ensure_within_allowed_root)
        for entry in files:
            if entry["name"].upper() == "FLUORESCENCE.H5" and not api.is_smb_path(entry["path"]):
                from vd2_fluorescence import linked_dat
                dat = linked_dat(entry["path"], api._ensure_within_allowed_root)
                if dat:
                    entry["fluorescence_dat"] = dat
        folders.sort(key=lambda item: item["name"].lower())
        files.sort(key=lambda item: item["name"].lower())

        return api._json_response(
            {
                "folder": normalized,
                "folders": folders,
                "files": files,
                "success": True,
            },
            session_id,
        )


    def _sample_notes(save=False):
        from flask import current_app
        from treatment_sample_notes import NotesConflict, read_notes, save_description
        session_id = api._current_session_id()
        if current_app.config.get("PYCONLYSE_REQUIRE_WEB_LOGIN"):
            from auth import browser_session
            claims = browser_session()
            if not claims or claims.get("password_change_required"):
                return api._error("Sign in to access sample notes.", session_id, 401)
        payload = api.request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("file_path"), str):
            return api._error("file_path is required", session_id)
        try:
            source = api._ensure_within_allowed_root(payload["file_path"])
            root = api.get_allowed_root()
            if api.is_smb_path(source):
                source, root = api._mapped_smb_local_file(source), api._mapped_smb_local_dir(root)
                if not source or not root:
                    raise ValueError("Open the original H5 on a locally mapped data drive.")
            path, root = api.Path(source).resolve(), api.Path(root).resolve()
            if not path.is_relative_to(root) or path.suffix.lower() not in {".h5", ".hdf5"} or not path.is_file():
                raise ValueError("Select an H5 file inside the treatment root.")
            notes = (save_description(path, root, payload.get("revision"), payload.get("description"))
                     if save else read_notes(path, root))
        except NotesConflict as exc:
            return api._error(str(exc), session_id, 409)
        except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
            return api._error(str(exc), session_id)
        response = api._json_response({"success": True, "notes": notes}, session_id)
        response.headers["Cache-Control"] = "no-store"
        return response

    def get_sample_notes():
        return _sample_notes()

    def update_sample_description():
        return _sample_notes(save=True)

    def get_file_info():
        session_id = api._current_session_id()
        file_path = api.request.args.get("file_path")
        data_type = api.request.args.get("data_type")
        if not file_path and data_type:
            file_path = api.session_store.snapshot(session_id).get("paths", {}).get(data_type)
        if not file_path:
            return api._error("file_path or data_type is required", session_id)

        try:
            normalized = api._ensure_readable_treatment_file(file_path)
            file_info = api.treatment_service.get_file_info(api.Path(normalized))
        except ValueError as exc:
            return api._error(str(exc), session_id)

        return api._json_response({"file_info": file_info, "success": True}, session_id)


    def _summary_info(source_path, suffix):
        if not api.is_smb_path(source_path):
            path = api._ensure_readable_treatment_file(source_path)
            return api.treatment_service.get_file_info(api.Path(path))
        if suffix == ".h5":
            mapped = api._mapped_smb_local_file(source_path)
            if mapped:
                return api.treatment_service.get_file_info(api.Path(mapped))
            if not api.smb_isfile(source_path):
                raise ValueError("Selected file does not exist")
            try:
                with api.open_smb_treatment_file(source_path) as source:
                    if source.seekable():
                        return api.treatment_service.get_h5_file_info(
                            api.Path(source_path), source
                        )
            except OSError as exc:
                raise ValueError("Could not open remote H5 for inspection") from exc
        # Non-seekable shares and the HIS/DAT parsers need a local file.
        cached = api._cache_assignable_source(source_path)
        return api.treatment_service.get_file_info(api.Path(cached["cached_path"]))

    def get_file_summary():
        session_id = api._current_session_id()
        file_path = api.request.args.get("file_path")
        if not file_path:
            return api._error("file_path is required", session_id)

        try:
            source_path = api._ensure_within_allowed_root(file_path)
            suffix = api._path_suffix(source_path)
            if suffix not in {".his", ".h5", ".dat"}:
                return api._json_response({"file_summary": {}, "success": True}, session_id)

            file_info = _summary_info(source_path, suffix)
            time_scale = str(file_info.get("time_scale") or "").strip()
            if not time_scale or time_scale == "??":
                time_scale = api._infer_time_scale_from_path(source_path)
            file_summary = {
                "file_path": source_path,
                "number_maps": file_info.get("number_maps"),
                "original_number_maps": file_info.get("original_number_maps"),
                "time_scale": time_scale,
                "timedelay_min": file_info.get("timedelay_min"),
                "timedelay_max": file_info.get("timedelay_max"),
                "wavelength_min": file_info.get("wavelength_min"),
                "wavelength_max": file_info.get("wavelength_max"),
            }
        except ValueError as exc:
            return api._error(str(exc), session_id)

        return api._json_response({"file_summary": file_summary, "success": True}, session_id)


    def preview_file():
        session_id = api._current_session_id()
        file_path = api.request.args.get("file_path")
        data_type = api.request.args.get("data_type")
        if not file_path and data_type:
            file_path = api.session_store.snapshot(session_id).get("paths", {}).get(data_type)
        if not file_path:
            return api._error("file_path or data_type is required", session_id)

        try:
            map_index = int(api.request.args.get("map_index", "0"))
        except ValueError:
            return api._error("map_index must be an integer", session_id)

        try:
            normalized = api._ensure_readable_treatment_file(file_path)
            preview = api.treatment_service.get_preview(api.Path(normalized), map_index=map_index)
        except ValueError as exc:
            return api._error(str(exc), session_id)

        return api._json_response({"preview": preview, "success": True}, session_id)


    def average_noise():
        session_id = api._current_session_id()
        try:
            summary = api.treatment_service.average_noise(session_id, api.session_store.snapshot(session_id))
        except ValueError as exc:
            return api._error(str(exc), session_id)

        return api._json_response({"noise": summary, **api._session_payload(session_id)}, session_id)


    def open_dat_preview():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        try:
            source = api._ensure_readable_treatment_file(str(payload.get("file_path") or ""))
            if api._path_suffix(source) != ".dat":
                raise ValueError("Preview requires a DAT file")
            cached = api._cache_assignable_source(source)
            path = str(cached["cached_path"])
            # Validate before changing the preview. ABS/BASE/NOISE assignments and
            # calculated results remain independent of the inspected DAT.
            api.treatment_service.validate_dat_preview(api.Path(path))
            api.session_store.set_dat_preview(session_id, path)
            return api._json_response({"success": True, "preview_source": source}, session_id)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            return api._error(str(exc), session_id)


    def load_v0_preview(session_id, source, recalculate):
        source = api._ensure_within_allowed_root(source)
        if api._path_suffix(source) not in {".dat", ".h5", ".hdf5"}:
            raise ValueError("Select a V0 H5 recording or an OD DAT file")
        if api.is_smb_path(source):
            path = api._cache_assignable_source(source)["cached_path"]
        else:
            path = api._ensure_readable_treatment_file(source)
        return api.treatment_service.load_v0_od(session_id, api.Path(path), recalculate=recalculate)


    def open_v0_preview():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        try:
            if not isinstance(payload, dict) or not isinstance(payload.get("file_path"), str) or not payload["file_path"].strip():
                raise ValueError("Select a V0 H5 recording or an OD DAT file")
            source = api._normalize_path(payload["file_path"])
            recalculate = payload.get("recalculate", False)
            if type(recalculate) is not bool:
                raise ValueError("recalculate must be a boolean")
            result = load_v0_preview(session_id, source, recalculate)
            api.session_store.set_v0_preview(session_id, source, recalculate)
            return api._json_response({"result": result, **api._session_payload(session_id)}, session_id)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return api._error(str(exc), session_id)


    def get_selection():
        session_id = api._current_session_id()
        try:
            raw_ranges = api.request.args.get("locked_ranges")
            options = {"locked_ranges": parse_locked_ranges(raw_ranges)} if raw_ranges is not None else {}
            selection = api.treatment_service.get_selection_view(
                api.session_store.snapshot(session_id),
                session_id=session_id,
                **options,
            )
        except ValueError as exc:
            return api._error(str(exc), session_id)

        return api._json_response({"selection": selection, "success": True}, session_id)


    def export_selection_average():
        session_id = api._current_session_id()
        payload = api.request.get_json(silent=True) or {}
        user_type = str(payload.get("user_type") or "").strip().lower()
        ranges_text = str(payload.get("ranges") or "")

        if not user_type:
            return api._error("user_type is required", session_id)

        try:
            exported = api.treatment_service.export_selection_average(
                api.session_store.snapshot(session_id),
                user_type,
                ranges_text,
                session_id=session_id,
            )
        except ValueError as exc:
            return api._error(str(exc), session_id)

        response_payload = api._session_payload(session_id)
        response_payload["exported"] = exported
        return api._json_response(response_payload, session_id)

    api.set_session_path = set_session_path
    api.cache_and_set_session_path = cache_and_set_session_path
    api.compress_and_set_session_path = compress_and_set_session_path
    api.list_files = list_files
    api.get_sample_notes = get_sample_notes
    api.update_sample_description = update_sample_description
    api.get_file_info = get_file_info
    api.get_file_summary = get_file_summary
    api.preview_file = preview_file
    api.average_noise = average_noise
    api.open_dat_preview = open_dat_preview
    api.open_v0_preview = open_v0_preview
    api.load_v0_preview = load_v0_preview
    api.get_selection = get_selection
    api.export_selection_average = export_selection_average
