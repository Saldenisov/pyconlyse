"""Read-only project comparison for terminal recordings after full H5 replay."""

import json

from vd2_project_files import MANIFEST_NAME, file_identity, load_manifest
from vd2_project_manifest import paired_project_record, paired_record_state


def _unchanged(path, stamp):
    if not stamp[1] or file_identity(path.stat()) != stamp:
        raise ValueError(f"File changed during project review: {path.name}")


def _paired_evidence(meta, expected, target, state):
    attrs = meta.attrs
    config = json.loads(attrs["configuration"])
    pinned = config.get("reuse_bruit")
    if pinned not in (None, "", "latest", "none", expected["bruit_artifact_id"]):
        raise ValueError("Selected Bruit differs from the VD2 capture")
    before = expected["machine"]
    gain = config.get("expected_mcp_gain")
    if gain is not None:
        measured = before.get("direct_tango", {}).get("camera", {}).get("mcp_gain")
        if type(gain) is not int or type(measured) is not int or gain != measured:
            raise ValueError("Planned gain differs from the VD2 capture")
    result = json.loads(attrs["summary"])
    # Only use a sidecar verified on disk and settings stored in the H5 itself.
    for key in ("metadata_path", "machine_after", "voice_note"):
        result.pop(key, None)
    if state == "current":
        result["metadata_path"] = target
    result["machine_before"] = before
    if "machine_after" in attrs:
        after = json.loads(attrs["machine_after"])
        for key in ("direct_tango", "streak_control", "vd2_clock", "time_calibration", "spectral_calibration"):
            if json.dumps(before.get(key), sort_keys=True) != json.dumps(after.get(key), sort_keys=True):
                raise ValueError(f"Final VD2 settings differ from the capture: {key}")
        result["machine_after"] = after
    # Data Treatment may have edited the description since acquisition.
    if "sample_description" in attrs:
        result["sample_description"] = attrs["sample_description"]
    if "voice_note" in meta:
        # The replay already verified the embedded bytes against this digest.
        note = meta["voice_note"].attrs
        result["voice_note"] = {
            "dataset": "/metadata/voice_note", "size_bytes": int(note["size_bytes"]),
            "sha256": note["sha256"], "mime": note["mime"], "transcript": note["transcript"],
        }
    return result


def review_project(h5, path, target, expected, state):
    """Propose an entry without opening the shared history for writing."""
    if "run" in expected:
        # V0's project manifest belongs to Real Zero. Runs use individual settings files.
        return {"state": "settings_only", "run_id": expected["run"]["id"], "settings": expected["settings"]}
    root = path.parent.parent
    sample = expected["sample_name"]
    if not isinstance(sample, str) or path.parent.name != sample:
        raise ValueError("VD2 sample folder differs from the recording")
    manifest = root / MANIFEST_NAME
    if manifest.is_symlink() or manifest.resolve(strict=True).parent != root:
        raise ValueError("Linked project manifest")
    stamp = file_identity(manifest.stat())
    data = load_manifest(manifest)
    meta = h5["metadata"]
    dark = data["artifacts"].get(expected["bruit_artifact_id"], {})
    if (dark.get("phase") != "BRUIT" or dark.get("status") != "completed"
            or dark.get("h5") != json.loads(meta.attrs["bruit_artifact"])):
        raise ValueError("Project Bruit differs from the verified VD2 recording")
    evidence = _paired_evidence(meta, expected, target, state)
    record = paired_project_record(root, path, evidence)
    status = paired_record_state(data, sample, record)
    _unchanged(manifest, stamp)
    review = {"state": status, "project_id": data["project_id"], "sample": sample, "job_id": record["job_id"]}
    if status == "missing":
        review["candidate"] = record
    return review
