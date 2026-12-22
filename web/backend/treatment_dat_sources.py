"""Lightweight VD2 result-to-signal index for the treatment tree."""
from functools import lru_cache
from pathlib import Path, PureWindowsPath

from vd2_project_manifest import MANIFEST_NAME, load_manifest


def _relative(value):
    path = PureWindowsPath(value or "")
    if path.anchor or ".." in path.parts or not path.name:
        return None
    return path.as_posix()


@lru_cache(maxsize=12)
def _index(manifest, mtime_ns, size, inode):
    # Directory listings refresh every five seconds. Never open or hash H5s here.
    data = load_manifest(manifest)
    artifacts = data["artifacts"]
    links = {}

    def add(dat, records):
        paths = []
        for record in records:
            if not record or record.get("status") != "completed":
                return
            source = _relative((record.get("h5") or {}).get("path"))
            if not source or not source.lower().endswith((".h5", ".hdf5")):
                return
            paths.append(source)
        if dat and paths:
            links.setdefault(dat, set()).add(tuple(paths))

    for item in artifacts.values():
        if item.get("phase") == "FLUORESCENCE":
            dat = (item.get("dat_paths") or {}).get("fluorescence")
            if dat:
                add(PureWindowsPath(dat).name, [item])
    for sample in data["samples"].values():
        paired = {run["job_id"]: run for run in sample.get("paired_runs", []) if run.get("job_id")}
        for result in sample.get("treatments", []):
            dat = _relative((result.get("dat") or {}).get("path"))
            ids = result.get("artifact_ids") or {}
            if "ABS+BASE" in ids:
                add(dat, [paired.get(ids["ABS+BASE"])])
            elif "ABS" in ids and "BASE" in ids:
                add(dat, [artifacts.get(ids[role]) for role in ("ABS", "BASE")])
    return {key: next(iter(matches)) if len(matches) == 1 else () for key, matches in links.items()}


def annotate_results(folder, files, allowed):
    results = [item for item in files if item["suffix"] == ".dat"]
    if not results:
        return
    folder = Path(folder)
    for project in (folder, folder.parent):
        try:
            manifest = Path(allowed(str(project / MANIFEST_NAME)))
            if manifest.is_symlink() or not manifest.is_file():
                continue
            stat = manifest.stat()
            index = _index(manifest, stat.st_mtime_ns, stat.st_size, stat.st_ino)
            for item in results:
                relative = (folder / item["name"]).relative_to(project).as_posix()
                if relative in index:
                    item["source_h5_paths"] = [str(allowed(str(project / source)))
                                               for source in index[relative]]
            break
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            # A missing or unreadable project must not prevent ordinary browsing.
            continue
