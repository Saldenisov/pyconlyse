"""Read-only treatment and acquisition views of one VD2 project."""

from collections import defaultdict
from pathlib import Path

from vd2_project_files import BRUIT_SETTINGS, InspectionFiles, is_bruit_id, load_manifest


def _paired_treatment_rows(data, sample, files, verify_files, include_results, *, only_run=None):
    runs = sample.get("paired_runs", [])
    by_run = defaultdict(list)
    if include_results and runs:
        for result in sample.get("treatments") or ():
            ids = result.get("artifact_ids") if isinstance(result, dict) else None
            run_id = ids.get("ABS+BASE") if isinstance(ids, dict) else None
            if isinstance(run_id, str) and (only_run is None or only_run == run_id):
                by_run[run_id].append(result)
    source_name = sample["name"]
    rows = []
    for run in runs:
        if not isinstance(run, dict) or not is_bruit_id(run.get("job_id")) or run.get("status") != "completed":
            continue
        run_id = run["job_id"]
        if only_run is not None and run_id != only_run:
            continue
        bruit_id = run.get("bruit_artifact_id")
        row = {
            "name": source_name, "selection_id": f"paired:{run_id}",
            "label": f"{source_name} · 10 Hz · {run.get('pairs_recorded', '?')} pairs · {run_id[:8]}",
            "description": sample.get("description", ""), "paired": True, "run_id": run_id,
            "first_map_with_electrons": run.get("first_map_with_electrons", True),
            "photodiode_mode": run.get("photodiode_mode", "off"),
            "bruit_reference": bruit_id, "ready": False, "error": "", "result_paths": {},
            "artifact_ids": {"ABS+BASE": run_id, "NOISE": bruit_id},
        }
        try:
            bruit = data["artifacts"].get(bruit_id)
            if not bruit or bruit.get("phase") != "BRUIT" or bruit.get("status") != "completed":
                raise ValueError("Paired recording requires its completed Bruit reference")
            source = files.resolve(run, verify=verify_files)
            if not Path(source).is_relative_to((files.root / source_name).resolve()):
                raise ValueError("Paired recording belongs to a different sample")
            noise = files.resolve(bruit, verify=verify_files)
            row.update(
                ready=True, inputs={"ABS+BASE": source, "NOISE": noise},
                bruit_sample=bruit["sample"], bruit_reused=bruit["sample"] != source_name,
                fingerprints={role: {key: artifact["h5"][key] for key in ("size_bytes", "sha256")}
                              for role, artifact in (("ABS+BASE", run), ("NOISE", bruit))},
            )
            if include_results:
                _treatment_results(files, by_run.get(run_id), row)
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            row.update(ready=False, error=str(exc))
        rows.append(row)
        if only_run is not None:
            break
    return rows


def _treatment_results(files, treatments, row):
    row.update(result_paths={}, result_path=None)
    for result in reversed(treatments or ()):
        if not isinstance(result, dict) or result.get("artifact_ids") != row["artifact_ids"]:
            continue
        mode = result.get("calc_mode") or ""
        if mode in row["result_paths"]:
            continue
        try:
            output = files.resolve(result, kind="dat")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        row["result_paths"][mode] = output
        if row["result_path"] is None:
            row["result_path"] = output


def _bruit_option(key, item):
    option = {"id": key, "sample": item["sample"], "completed_at": item.get("completed_at"), "status": item["status"]}
    if item.get("measurement_type") == "fluorescence" and item["status"] == "completed" and item.get("h5"):
        values = (item.get("machine_before") or {}).get("streak_control", {}).get("values", {})
        option["fluorescence_settings"] = {field: values.get(field) for field in BRUIT_SETTINGS}
    return option


def _recorded_at(artifact):
    return str(artifact.get("completed_at") or artifact.get("created_at") or "")


def _standard_inputs(data, sample, files, verify_files, include_results):
    name = sample["name"]
    row = {"name": name, "inputs": {}, "ready": False, "error": "", "artifact_ids": {}, "fingerprints": {}}
    try:
        for role, identity in {"BASE": sample.get("phases", {}).get("BASE"),
                               "ABS": sample.get("phases", {}).get("ABSORPTION"),
                               "NOISE": sample.get("bruit_reference")}.items():
            artifact = data["artifacts"].get(identity)
            expected = {"BASE": "BASE", "ABS": "ABSORPTION", "NOISE": "BRUIT"}[role]
            if not artifact or artifact.get("status") != "completed" or artifact.get("phase") != expected:
                raise ValueError(f"Missing completed {expected}")
            if role != "NOISE" and artifact.get("sample") != name:
                raise ValueError(f"{role} belongs to a different sample")
            row["inputs"][role] = files.resolve(artifact, verify=verify_files)
            row["artifact_ids"][role] = identity
            row["fingerprints"][role] = {key: artifact["h5"][key] for key in ("size_bytes", "sha256")}
            if role == "NOISE":
                row["bruit_sample"] = artifact.get("sample")
                row["bruit_reused"] = artifact.get("sample") != name
        row["ready"] = True
        if include_results:
            _treatment_results(files, sample.get("treatments"), row)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        row["error"] = str(exc)
    return row


def inspect_export_inputs(path, sample_name, paired_run_id=None):
    """Pin only the selected acquisition and its verified exports for the worker queue."""
    path = Path(path)
    data = load_manifest(path)
    project = {"manifest_path": str(path), "project_id": data["project_id"], "project_folder": str(path.parent)}
    sample = data["samples"].get(sample_name)
    if sample is None:
        return project, None
    files = InspectionFiles(path.parent, None)
    if paired_run_id is None:
        return project, _standard_inputs(data, sample, files, verify_files=False, include_results=True)
    rows = _paired_treatment_rows(data, sample, files, verify_files=False, include_results=True, only_run=paired_run_id)
    return project, rows[0] if rows else None


def inspect_project(path, allowed=None, verify_files=True, include_results=False, include_paired=False,
                    sample_name=None):
    path = Path(path)
    data = load_manifest(path)
    files = InspectionFiles(path.parent, allowed)
    grouped = defaultdict(list)
    for artifact in data["artifacts"].values():
        if sample_name is None or sample_name == artifact["sample"]:
            grouped[artifact["sample"]].append(artifact)
    samples = []
    for name, sample in data["samples"].items():
        if sample_name is not None and name != sample_name:
            continue
        row = {"name": name, "description": sample.get("description", ""),
               "folder": str(path.parent / sample["folder"]),
               "measurements": [{"id": item["id"], "phase": item["phase"], "status": item.get("status"),
                                 "frames": item.get("frames_requested"), "error": item.get("error", ""),
                                 "recorded_at": item.get("completed_at") or item.get("created_at"),
                                 "selected": sample["phases"].get(item["phase"]) == item["id"]}
                                for item in sorted(grouped[name], key=_recorded_at, reverse=True)],
               "bruit_reference": sample.get("bruit_reference"),
               "pending_bruit_reference": sample.get("pending_bruit_reference"),
               "paired_runs": sample.get("paired_runs", [])}
        for measurement in row["measurements"]:
            if measurement["phase"] == "FLUORESCENCE" and measurement["status"] == "completed":
                signal = data["artifacts"][measurement["id"]]
                try:
                    measurement["h5_path"] = files.resolve(signal, verify=False)
                    measurement["treatment_warning"] = signal.get("treatment_warning", "")
                    dat = (signal.get("dat_paths") or {}).get("fluorescence")
                    if dat and Path(dat).suffix.lower() == ".dat":
                        measurement["dat_path"] = str(path.parent / Path(dat).name)
                except (ValueError, OSError, KeyError) as exc:
                    measurement["treatment_warning"] = str(exc)
        row.update(_standard_inputs(data, sample, files, verify_files, include_results))
        paired = _paired_treatment_rows(data, sample, files, verify_files, include_results) if include_paired else []
        if row["ready"] or not paired or {"BASE", "ABSORPTION"}.intersection(sample["phases"]):
            samples.append(row)
        samples.extend(paired)
    return {"manifest_path": str(path), "project_folder": str(path.parent), "project_id": data["project_id"], "samples": samples,
            "bruit_options": [_bruit_option(key, item)
                              for key, item in data["artifacts"].items()
                              if item.get("phase") == "BRUIT" and item.get("status") in {"completed", "saved", "processing"}]}
