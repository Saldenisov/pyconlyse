"""Publish DAT provenance and reconcile interrupted local publications without recalculating OD."""

from copy import deepcopy
from pathlib import Path

from treatment_manifest import local_dat_entries
from treatment_network_path import is_smb_path
from vd2_project_manifest import fingerprint


def _identity(path):
    """The staged file keeps its identity across a same-directory atomic rename."""
    path = Path(path)
    before = path.stat()
    digest = fingerprint(path)
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("DAT changed during verification")
    return {**digest, "device": after.st_dev, "inode": after.st_ino, "mtime_ns": after.st_mtime_ns}


def _publish_manifests(api, job_id, recipe, state, saved, preparation, *, expected_entries=None):
    folder = recipe.get("kind") == "standard_folder_set"
    workflow = {"kind": "standard_folder_set" if folder else "queue_recipe",
                "profile": recipe.get("profile"), "label": recipe.get("label"), "queue_job_id": job_id}
    options = {"expected_entries": expected_entries} if expected_entries is not None else {}
    api.record_treatment_manifest(saved, session_state=state, workflow=workflow,
                                  recipe=recipe, preparation=preparation, **options)
    project = (recipe.get("provenance") or {}).get("vd2_project")
    if project and not folder:
        api.record_project_treatment(project, saved, preparation, queue_job_id=job_id)


def publish_result(api, job_id, recipe, runtime_id, state, result, preparation, *, reference=None):
    """Persist the expected local file before rename and its receipt before either manifest."""
    queue = api.treatment_queue_store
    queue.update_job(job_id, phase="saving", message="Saving optical-density DAT result.")
    output = str((recipe.get("output") or {}).get("path") or "")
    manifest_state = dict(state)
    if reference:
        manifest_state["spectral_reference"] = reference

    previous_entries = None

    def before_publish(staged, saved):
        nonlocal previous_entries
        if Path(saved["save_path"]) != Path(output):
            raise ValueError("DAT destination differs from the reserved output")
        fields = ("save_folder", "exp_type", "calc_mode", "spectral_reference",
                  "first_map_with_electrons", "folder_path", "paths", "path_sources")
        previous_entries = local_dat_entries(output)
        queue.checkpoint_publication(job_id, {
            "identity": _identity(staged), "saved": saved, "preparation": preparation, "result": result,
            "previous_entries": previous_entries,
            "state": {key: manifest_state[key] for key in fields if key in manifest_state},
        })

    if queue.durable and output and not is_smb_path(output):
        saved = api._save_queued_result(runtime_id, state, before_publish=before_publish)
    else:
        saved = api._save_queued_result(runtime_id, state)
    queue.update_job(job_id, saved=saved, phase="publishing", message="Recording DAT provenance.")
    _publish_manifests(api, job_id, recipe, manifest_state, saved, preparation, expected_entries=previous_entries)
    return {"result": result, "saved": saved, "preparation": preparation}


def reconcile_publication(api, job):
    """Only complete a matching local DAT. Never run conversion, cleaning, calculation or saving."""
    receipt = job["_publication"]
    recipe = job["recipe"]
    saved = deepcopy(receipt["saved"])
    output = recipe["output"]
    source = saved["save_path"]
    state = receipt["state"]
    if not source or is_smb_path(source) or is_smb_path(output["path"]):
        raise ValueError("Recovery requires a local DAT")
    path = Path(source)
    if (path != Path(output["path"]) or path.suffix.lower() != ".dat" or path.is_symlink()
            or path.parent != Path(state["save_folder"]) or path.parent != Path(output["save_folder"])
            or path.name != output["save_file_name"]):
        raise ValueError("DAT no longer matches the reserved location")
    api._ensure_within_allowed_root(str(path.resolve()))
    project = (recipe.get("provenance") or {}).get("vd2_project")
    if project:
        api._ensure_within_allowed_root(str(Path(project["manifest_path"]).resolve()))
    if (not path.is_file() or _identity(path) != receipt["identity"]
            or saved["bytes"] != receipt["identity"]["size_bytes"]):
        raise ValueError("The published DAT is missing or has changed")
    _publish_manifests(api, job["job_id"], recipe, state, saved, receipt["preparation"],
                       expected_entries=receipt.get("previous_entries", []))
    return {"result": receipt["result"], "saved": saved, "preparation": receipt["preparation"]}
