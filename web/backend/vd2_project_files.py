"""Shared validation for local VD2 inputs and portable manifest references."""

import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import time

MANIFEST_NAME = "vd2-manifest.json"
SCHEMA = "pyconlyse.vd2.project"
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
BRUIT_SETTINGS = ("time_range", "streak_mode", "gate_mode", "mcp_gain", "wavelength_nm", "grating",
                  "acquire_exposure_time", "analog_integration_count", "delay_trigger_mode", "delay_a", "delay_e")


def is_bruit_id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def _manifest_io(operation, *args):
    """Retry only a failed file operation, never a project mutation or device command."""
    deadline = time.monotonic() + 0.4
    while True:
        try:
            return operation(*args)
        except PermissionError as exc:
            # Windows open() can translate a sharing violation to EACCES
            # without a winerror. MoveFileEx also reports access denied.
            if (os.name != "nt" or getattr(exc, "winerror", None) not in (None, 5, 32, 33)
                    or time.monotonic() >= deadline):
                raise
            time.sleep(0.005)


def replace_manifest(temporary, path):
    _manifest_io(os.replace, temporary, path)


def _read_manifest_bytes(path):
    with path.open("rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if size > MAX_MANIFEST_BYTES:
            raise ValueError("VD2 manifest exceeds 8 MiB")
        raw = handle.read(size + 1)
    if len(raw) != size:
        raise ValueError("VD2 manifest changed while reading")
    return raw


def load_manifest(path):
    # Close before decoding. Readers keep their original snapshot while a
    # concurrent writer atomically replaces the directory entry.
    data = json.loads(_manifest_io(_read_manifest_bytes, Path(path)).decode("utf-8"))
    if (not isinstance(data, dict) or data.get("schema") != SCHEMA
            or type(data.get("version")) is not int or data["version"] != 1
            or not isinstance(data.get("project_id"), str)
            or not isinstance(data.get("samples"), dict) or not isinstance(data.get("artifacts"), dict)):
        raise ValueError("Not a supported VD2 project manifest")
    for name, sample in data["samples"].items():
        if (not isinstance(sample, dict) or sample.get("name") != name or sample.get("folder") != name
                or not isinstance(sample.get("phases"), dict) or PureWindowsPath(name).name != name
                or PureWindowsPath(name).drive or name in {".", ".."}):
            raise ValueError("Invalid manifest sample identity")
        references = (*sample["phases"].values(), sample.get("bruit_reference"), sample.get("pending_bruit_reference"))
        if any(value is not None and not isinstance(value, str) for value in references):
            raise ValueError("Invalid manifest sample reference")
    for identity, artifact in data["artifacts"].items():
        if (not isinstance(artifact, dict) or artifact.get("id") != identity
                or not isinstance(artifact.get("sample"), str) or artifact["sample"] not in data["samples"]
                or not isinstance(artifact.get("phase"), str)
                or artifact["phase"] not in {"BRUIT", "BASE", "ABSORPTION", "FLUORESCENCE"}
                or not isinstance(artifact.get("status", ""), str)):
            raise ValueError("Invalid manifest acquisition identity")
    return data


def file_identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def fingerprint(path):
    """Report the size of the bytes read and reject replacements while hashing."""
    path = Path(path)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        initial = os.fstat(handle.fileno())
        block = memoryview(bytearray(min(max(initial.st_size, 1), 1024 * 1024)))
        total = 0
        while size := handle.readinto(block):
            digest.update(block[:size])
            total += size
        final = os.fstat(handle.fileno())
    # On Windows, descriptor and path ctime can mean different things.
    # Compare ctime only between snapshots taken through the same API.
    current = path.stat()
    if (total != initial.st_size or file_identity(initial) != file_identity(final)
            or not os.path.samestat(final, current)
            or (final.st_size, final.st_mtime_ns) != (current.st_size, current.st_mtime_ns)):
        raise ValueError(f"Manifest input changed: {path}")
    return {"size_bytes": total, "sha256": digest.hexdigest()}


class InspectionFiles:
    """One project inspection. Only repeated, unchanged local Bruit shares a digest."""

    def __init__(self, root, allowed):
        self.root = root.resolve()
        self.allowed = allowed
        self._noise = {}

    def resolve(self, artifact, kind="h5", *, verify=True):
        shared = kind == "h5" and artifact.get("phase") == "BRUIT"
        digest = self._noise_fingerprint if shared else fingerprint
        return _artifact_file(self.root, artifact, kind, self.allowed, verify, digest)

    def _noise_fingerprint(self, path):
        stamp = file_identity(path.stat())
        if not stamp[1] or path.as_posix().startswith("//"):
            return fingerprint(path)
        cached = self._noise.get(path)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        result = fingerprint(path)
        if stamp != file_identity(path.stat()):
            raise ValueError(f"Manifest input changed: {path}")
        self._noise[path] = stamp, result
        return result


def artifact_file(root, artifact, kind="h5", allowed=None, verify=True):
    return _artifact_file(root.resolve(), artifact, kind, allowed, verify, fingerprint)


def _artifact_file(root, artifact, kind, allowed, verify, digest):
    relative = artifact.get(kind, {}).get("path", "")
    windows = PureWindowsPath(relative)
    if not relative or windows.drive or windows.root or ".." in windows.parts:
        raise ValueError("Manifest file paths must stay inside the project folder")
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Manifest file escapes the project folder")
    if allowed is not None:
        allowed(str(path))
    if not path.is_file():
        raise ValueError(f"Manifest input is missing: {path}")
    expected = artifact[kind]
    if verify and digest(path) != {key: expected.get(key) for key in ("size_bytes", "sha256")}:
        raise ValueError(f"Manifest input changed: {path}")
    return str(path)
