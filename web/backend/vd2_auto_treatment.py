"""Publish the default VD2 OD exports after the raw recording is committed."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import h5py
import numpy as np

from treatment_network_path import is_smb_path
from treatment_service import TreatmentDataService
from treatment_spectral_od import SPECTRAL_SUM, default_reference, paired_reference
from utilities.dataio.vd2_default_od import binned_exports, standard_exports
from vd2_sample_notes import export_stem
from vd2_project_inspection import inspect_export_inputs
from vd2_project_manifest import record_project_treatment
from vd2_publication import publish_new


_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vd2-dat")


def enqueue_default_results(manifest_path, sample_name, report, *, paired_run_id=None):
    """Pin completed inputs before queueing file-only work outside acquisition."""
    try:
        project, sample = inspect_export_inputs(manifest_path, sample_name, paired_run_id)
        if not sample or not sample["ready"]:
            if paired_run_id:
                raise ValueError((sample or {}).get("error") or "Paired inputs are missing from the manifest")
            return
        report(treatment_status="processing")
        _executor.submit(_process_default_results, project, sample, report)
    except Exception as exc:
        report(treatment_status="failed", treatment_warning=f"DAT export unavailable: {exc}")


def _validate_axes(paths, source):
    with h5py.File(source, "r") as handle:
        waves, delays = handle["wavelengths"][:], handle["timedelays"][:]
    for path in paths.values():
        if path != source:
            with h5py.File(path, "r") as handle:
                if not (np.array_equal(waves, handle["wavelengths"][:])
                        and np.array_equal(delays, handle["timedelays"][:])):
                    raise ValueError("Bruit, Base and Absorption axes differ")


def _available_name(folder, stem):
    name = f"{stem}.dat"
    suffix = 2
    while (folder / name).exists():
        name = f"{stem}_{suffix}.dat"
        suffix += 1
    return name


def _publish_numbered(staged, destination):
    """Keep the formatted file and try the next name if another writer won."""
    candidate = destination
    suffix = 2
    while True:
        try:
            publish_new(staged, candidate)
            return candidate
        except FileExistsError:
            candidate = destination.with_name(f"{destination.stem}_{suffix}{destination.suffix}")
            suffix += 1


def _prepare_group(mode, pending, paths, paired):
    """Share a pass only when both outputs in a group are missing."""
    try:
        if mode == "averaged" and SPECTRAL_SUM in pending:
            together = paired and "paired_spectral" in pending and "photodiode_2d" in pending
            return standard_exports(paths, paired, with_binned=together)
        if mode == "paired_spectral" and "photodiode_2d" in pending:
            return binned_exports(Path(paths["ABS+BASE"]))
    except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError):
        # Recalculate separately so a bad reference or scope cannot hide a valid DAT.
        pass
    return {}


def _process_default_results(project, sample, report):
    service = TreatmentDataService()
    runtime = uuid4().hex
    paired = sample.get("paired", False)
    paths = sample["inputs"]
    role = "ABS+BASE" if paired else "ABS"
    source = Path(paths[role])
    destination = Path(project["project_folder"])
    stem = sample["name"]
    procedure = {
        "exp_type": "HIS+NOISE" if paired else "ABS+BASE+NOISE",
        "paths": paths, "path_sources": paths, "save_folder": str(destination),
        "first_map_with_electrons": sample.get("first_map_with_electrons", True),
    }
    provenance = {
        "manifest_path": project["manifest_path"], "project_id": project["project_id"],
        "sample": sample["name"], "artifact_ids": sample["artifact_ids"],
    }
    saved_paths, errors = {}, []
    try:
        _validate_axes(paths, paths[role])
        with h5py.File(source, "r") as handle:
            stem = export_stem(stem, handle)
        modes = [("averaged", "average"), (SPECTRAL_SUM, "spectral")]
        if paired and sample.get("photodiode_mode") == "correct":
            modes.extend([("paired_spectral", "paired_spectral"), ("photodiode_2d", "photodiode_2d")])
        pending = {}
        for mode, suffix in modes:
            existing = sample["result_paths"].get(mode)
            if existing and Path(existing).parent == destination:
                saved_paths[mode] = existing
            else:
                pending[mode] = suffix
        prepared = {}
        for mode, suffix in pending.items():
            reference = None
            try:
                if mode not in prepared:
                    prepared = _prepare_group(mode, pending, paths, paired)
                if isinstance(prepared.get(mode), ValueError):
                    errors.append(f"{suffix}: {prepared.pop(mode)}")
                    continue
                if mode in prepared:
                    reference = prepared[mode][2]
                elif mode in ("paired_spectral", "photodiode_2d"):
                    from utilities.dataio.vd2_photodiode import reference_region
                    with h5py.File(source, "r") as handle:
                        reference = reference_region(handle)
                elif mode == SPECTRAL_SUM:
                    with h5py.File(source, "r") as handle:
                        reference = paired_reference(handle) if paired else default_reference(handle)
                if reference is not None:
                    reference = {**reference, "source": paths[role]}
                file_stem = f"{stem}_{suffix}"
                name = _available_name(destination, file_stem) if is_smb_path(str(destination)) else f"{file_stem}.dat"
                state = {**procedure, "calc_mode": mode, "spectral_reference": reference,
                         "save_file_name": name}
                if mode in prepared:
                    data, info, _ = prepared.pop(mode)
                else:
                    data, info, _ = service.calculate_od(runtime, state)
                try:
                    saved = service.save_computed_od(data, info, state, publish_local=_publish_numbered)
                finally:
                    del data
                saved_paths[mode] = saved["save_path"]
                record_project_treatment(
                    {**provenance, "calc_mode": mode,
                     "spectral_reference": {key: value for key, value in (reference or {}).items() if key != "source"}},
                    saved, {},
                )
            except Exception as exc:
                errors.append(f"{suffix}: {exc}")
    except Exception as exc:
        errors.append(str(exc))
    finally:
        service.reset_runtime(runtime)
    status = "completed" if not errors else "partial" if saved_paths else "failed"
    report(treatment_status=status, dat_paths=saved_paths,
           treatment_warning=f"DAT export: {' | '.join(errors)}" if errors else "")
