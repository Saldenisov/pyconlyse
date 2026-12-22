"""Persist capture snapshots without polling devices during deferred H5 conversion."""

import json
from pathlib import Path

from vd2_project_manifest import MANIFEST_NAME, load_manifest


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def write_instrument_metadata(metadata_attrs, machine_before, machine_after=None):
    """Keep the original readbacks, including nulls and distinct arm-time values."""
    for key, snapshot in (("machine_before", machine_before), ("machine_after", machine_after)):
        if snapshot is not None:
            metadata_attrs[key] = _json(snapshot)
    if not machine_before:
        return
    direct = machine_before.get("direct_tango") or {}
    controls = (machine_before.get("streak_control") or {}).get("values") or {}
    device = direct.get("kymera_device")
    optics = direct.get("optics")
    if optics is None:
        # Older RemoteEx snapshots keep the optics in the Tango device table.
        for name, entry in (machine_before.get("devices") or {}).items():
            if "kymera" in name.lower():
                device, optics = name, entry.get("values")
                break
    if device:
        metadata_attrs["kymera_device"] = device
    if optics is not None:
        metadata_attrs["kymera_settings"] = _json(optics)
    camera = direct.get("camera")
    if camera is not None or controls:
        metadata_attrs["streak_camera_settings"] = _json(camera if camera is not None else controls)
    if controls:
        metadata_attrs["streak_control_values"] = _json(controls)
    sweep = direct.get("time_range", controls.get("time_range"))
    if sweep is not None:
        metadata_attrs["time_range"] = sweep


def write_sequence_metadata(metadata_attrs, request):
    """Bind the pending artifact, never the latest sample or live device state."""
    root = Path(request.output_root)
    path = root / MANIFEST_NAME
    identity = getattr(request, "manifest_artifact_id", None)
    if not identity and not path.exists():
        return  # Standalone HIS import without a project.
    project = load_manifest(path)
    relative = Path(request.his_path).resolve().relative_to(root.resolve()).as_posix()
    # Web processes started before the artifact-ID field was introduced also
    # spawn new workers. An exact pending HIS path identifies those jobs.
    matches = [
        item for key, item in project["artifacts"].items()
        if (not identity or key == identity) and item["sample"] == request.run_name
        and item["phase"] == request.phase and item.get("his", {}).get("path") == relative
        and item.get("frames_requested") == request.frames_per_his
        and item.get("status") in {"acquiring", "saved", "processing"}
    ]
    if not matches and not identity and request.direct_rate_hz is None:
        return
    if len(matches) != 1:
        raise ValueError("Cannot identify the captured VD2 instrument settings; HIS retained")
    artifact = matches[0]
    metadata_attrs["manifest_project_id"] = project["project_id"]
    metadata_attrs["manifest_artifact_id"] = artifact["id"]
    write_instrument_metadata(metadata_attrs, artifact.get("machine_before"), artifact.get("machine_after"))
