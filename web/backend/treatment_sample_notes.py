"""Read VD2 voice notes and publish description-only edits to completed captures."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from threading import Lock

import h5py
import numpy as np

import vd2_project_manifest as project
from vd2_sample_notes import MAX_AUDIO, validate_voice


_standalone_edits = Lock()


class NotesConflict(ValueError):
    """The original capture or project changed while the editor was open."""


def _snapshot(path):
    stat = path.stat()
    identity = f"{path}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"
    return {"size_bytes": stat.st_size, "revision": hashlib.sha256(identity.encode()).hexdigest()}


def _local_item(parent, name, kind):
    if not isinstance(parent.get(name, getlink=True), h5py.HardLink):
        raise ValueError(f"Missing or linked H5 {name}")
    item = parent[name]
    if not isinstance(item, kind):
        raise ValueError(f"Invalid H5 {name}")
    return item


def _text(value):
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _voice(group):
    ds = _local_item(group, "voice_note", h5py.Dataset)
    if (ds.is_virtual or ds.external or ds.ndim != 1 or ds.dtype != np.uint8
            or not 0 < ds.size <= MAX_AUDIO or ds.chunks and ds.chunks[0] > MAX_AUDIO):
        raise ValueError("Invalid voice note format")
    audio = ds[:].tobytes()
    if (len(audio) != ds.attrs.get("size_bytes", len(audio))
            or hashlib.sha256(audio).hexdigest() != _text(ds.attrs.get("sha256", ""))):
        raise ValueError("Voice note checksum mismatch")
    return validate_voice({"mime": _text(ds.attrs.get("mime", "")),
                           "transcript": _text(ds.attrs.get("transcript", "")),
                           "data": base64.b64encode(audio).decode("ascii")})


def _manifest_path(path, root):
    for folder in path.parents:
        if not folder.is_relative_to(root):
            break
        candidate = folder / project.MANIFEST_NAME
        if candidate.is_symlink():
            raise ValueError("Linked project manifest")
        if candidate.is_file():
            return candidate
    return None


def _record(path, manifest):
    data = project.load_manifest(manifest)
    relative = path.relative_to(manifest.parent)
    records = [(data["samples"][item["sample"]], item) for item in data["artifacts"].values()]
    for sample in data["samples"].values():
        records.extend((sample, run) for run in sample.get("paired_runs", []))
    matches = [(sample, item) for sample, item in records
               if Path((item.get("h5") or {}).get("path", "")) == relative]
    if len(matches) != 1 or matches[0][1].get("status") != "completed":
        raise NotesConflict("This file is not a unique completed recording in the project manifest.")
    sample, record = matches[0]
    if record.get("phase") == "BRUIT" and any(
            item.get("bruit_artifact_id") == record["id"] for _, item in records):
        raise NotesConflict("Shared Bruit is pinned by a paired recording. Edit the signal H5 instead.")
    return data, sample, record


def read_notes(path, root):
    result = {**_snapshot(path), "description": "", "voice": None, "read_only": "", "manifest": False}
    with h5py.File(path, "r") as handle:
        if "metadata" not in handle:
            return dict(result, read_only="No VD2 sample metadata in this file.")
        group = _local_item(handle, "metadata", h5py.Group)
        attrs = group.attrs
        result["description"] = _text(attrs.get("sample_description", ""))
        if "voice_note" in group:
            try:
                result["voice"] = _voice(group)
            except (ValueError, TypeError, OSError, RuntimeError):
                result["voice_error"] = "Could not verify the embedded voice note."
        phase = _text(attrs.get("phase", ""))
        if _text(attrs.get("status", "completed")) != "completed":
            result["read_only"] = "Only completed measurements can be edited."
        elif (phase not in {"ABS", "BASE", "NOISE", "PAIRED", "FLUORESCENCE"}
              and "sample_description" not in attrs and "voice_note" not in group):
            result["read_only"] = "No VD2 sample metadata in this file."
    try:
        manifest = _manifest_path(path, root)
        if manifest:
            result["manifest"] = True
            _record(path, manifest)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        result["read_only"] = f"Read only. {exc}"
    if _snapshot(path)["revision"] != result["revision"]:
        raise NotesConflict("Measurement changed. Reload the notes.")
    return result


def save_description(path, root, revision, description):
    if not isinstance(description, str) or "\0" in description or len(description) > 4000:
        raise ValueError("Description must be text of at most 4000 characters.")
    original = read_notes(path, root)
    if original["read_only"]:
        raise NotesConflict(original["read_only"])
    if original["revision"] != revision:
        raise NotesConflict("Measurement changed. Reload the notes before editing.")
    if original["description"] == description:
        return original

    # Stage beside the source. Never modify a shared dataset or re-encode a frame.
    manifest = _manifest_path(path, root)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".vd2-edit-") as work:
        staged = Path(work) / "edited.tmp"
        shutil.copy2(path, staged)
        before = project.fingerprint(staged) if manifest else None
        with h5py.File(staged, "r+") as handle:
            group = _local_item(handle, "metadata", h5py.Group)
            group.attrs["sample_description"] = description
        with h5py.File(staged, "r") as handle:
            if _text(handle["metadata"].attrs["sample_description"]) != description:
                raise ValueError("Could not verify the saved description.")
        after = project.fingerprint(staged) if manifest else None

        # No copying or hashing under the lock used by acquisition.
        with project.project_writer(manifest) if manifest else _standalone_edits:
            if _snapshot(path)["revision"] != revision or _manifest_path(path, root) != manifest:
                raise NotesConflict("Measurement changed. Reload the notes before editing.")
            if manifest:
                data, sample, record = _record(path, manifest)
                if any(record["h5"].get(key) != value for key, value in before.items()):
                    raise NotesConflict("H5 no longer matches the project manifest. Nothing saved.")
                record["h5"].update(after)
                record["sample_description"] = description
                sample["description"] = description
                # Keep the edited project readable under load_manifest's size limit.
                encoded = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
                if len(encoded.encode("utf-8")) + 128 > 8 * 1024 * 1024:
                    raise ValueError("Description would exceed the 8 MiB project manifest limit.")
                backup = Path(work) / "original.tmp"
                os.link(path, backup)
            os.replace(staged, path)
            if manifest:
                try:
                    project._write(manifest, data)
                except Exception:
                    os.replace(backup, path)
                    raise
            return {**_snapshot(path), "description": description, "manifest": bool(manifest)}
