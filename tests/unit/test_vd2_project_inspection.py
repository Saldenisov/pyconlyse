"""VD2 inspection reuses common Bruit evidence only within one read-only operation."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import vd2_project_manifest as project
import vd2_project_files as files


def make_project(root, count=3, payload=b"dark"):
    samples = {}
    artifacts = {}
    path = root / project.MANIFEST_NAME
    dark = "d" * 32

    def write(name, filename, content):
        source = root / name / filename
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(content)
        return {"path": f"{name}/{filename}", **project.fingerprint(source)}

    for index in range(count):
        name = f"sample{index}"
        sample = samples[name] = dict(name=name, folder=name, phases={}, bruit_reference=dark)
        if not index:
            artifacts[dark] = dict(id=dark, sample=name, phase="BRUIT", status="completed",
                                   h5=write(name, "bruit.h5", payload))
            sample["phases"]["BRUIT"] = dark
        for phase in ("BASE", "ABSORPTION"):
            identity = phase + str(index)
            sample["phases"][phase] = identity
            artifacts[identity] = dict(id=identity, sample=name, phase=phase, status="completed",
                                       created_at="2026-12-22", h5=write(name, phase + ".h5", b"data"))
        sample["paired_runs"] = [dict(job_id=f"{index:032x}", status="completed", bruit_artifact_id=dark,
                                      pairs_recorded=5, h5=write(name, "paired.h5", b"paired"))]
    path.write_text(json.dumps(dict(schema=project.SCHEMA, version=1, project_id="fixture",
                                    samples=samples, artifacts=artifacts)), encoding="utf-8")
    return path


def test_repeated_bruit_is_hashed_once_but_every_access_is_authorized(tmp_path, monkeypatch):
    manifest = make_project(tmp_path)
    calls, allowed = [], []
    original = files.fingerprint

    def count(path):
        calls.append(path.name)
        return original(path)

    monkeypatch.setattr(files, "fingerprint", count)
    for iteration in (1, 2):
        data = project.inspect_project(manifest, allowed=allowed.append, include_paired=True)
        rows = data["samples"]
        assert [row["name"] for row in rows] == [f"sample{i}" for i in range(3) for _ in range(2)]
        assert all(row["ready"] for row in rows)
        assert calls.count("bruit.h5") == iteration
        assert sum(Path(p).name == "bruit.h5" for p in allowed) == 6 * iteration
        assert [item["phase"] for item in rows[0]["measurements"]] == ["BASE", "ABSORPTION", "BRUIT"]


@pytest.mark.parametrize("change", ["replace", "modify", "deny", "remove"])
def test_inspection_checks_each_reference_again_after_a_change(tmp_path, change):
    path = make_project(tmp_path)
    noise = tmp_path / "sample0" / "bruit.h5"
    calls = 0

    def allowed(filename):
        nonlocal calls
        if Path(filename) == noise:
            calls += 1
            if calls == 2:
                if change == "replace":
                    new = tmp_path / "new"
                    new.write_bytes(b"fake")
                    new.replace(noise)
                elif change == "modify":
                    noise.write_bytes(b"changed")
                elif change == "remove":
                    noise.unlink()
                else:
                    raise ValueError("Access denied")

    rows = project.inspect_project(path, allowed=allowed, include_paired=True)["samples"]
    assert rows[0]["ready"] and not rows[1]["ready"]
    assert rows[2]["ready"] == (change == "deny")
    assert calls == 6


def test_same_path_with_conflicting_manifest_hash_is_rejected(tmp_path):
    path = make_project(tmp_path)
    data = project.load_manifest(path)
    other = "e" * 32
    dark = data["artifacts"]["d" * 32]
    data["artifacts"][other] = {**dark, "id": other, "h5": {**dark["h5"], "sha256": "0" * 64}}
    data["samples"]["sample1"]["bruit_reference"] = other
    path.write_text(json.dumps(data))
    rows = project.inspect_project(path)["samples"]
    assert [row["ready"] for row in rows] == [True, False, True]
    assert "changed" in rows[1]["error"]


def test_filtered_unverified_inspection_never_digests_inputs(tmp_path, monkeypatch):
    path = make_project(tmp_path, 10)
    monkeypatch.setattr(files, "fingerprint", lambda _: pytest.fail("unexpected hash"))
    rows = project.inspect_project(path, verify_files=False, include_paired=True, sample_name="sample7")["samples"]
    assert [row["name"] for row in rows] == ["sample7", "sample7"]
    assert rows[0]["ready"] and rows[1]["ready"]


def test_fingerprint_detects_replacement_even_at_same_size(tmp_path, monkeypatch):
    source = tmp_path / "source.h5"
    source.write_bytes(b"old")
    replacement = tmp_path / "replacement.h5"
    replacement.write_bytes(b"new")
    original_stat = Path.stat
    replaced = False

    def replace_before_stat(self, *args, **kwargs):
        nonlocal replaced
        if self == source and not replaced:
            replaced = True
            replacement.replace(source)
        return original_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", replace_before_stat)
    with pytest.raises(ValueError, match="changed"):
        project.fingerprint(source)
    assert source.read_bytes() == b"new"


def test_ctime_from_path_and_handle_can_use_different_windows_clocks(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import hashlib

    source = tmp_path / "input.h5"
    source.write_bytes(b"data")
    actual = files.os.fstat

    def changed_clock(handle):
        snapshot = actual(handle)
        return SimpleNamespace(st_dev=snapshot.st_dev, st_ino=snapshot.st_ino, st_size=snapshot.st_size,
                               st_mtime_ns=snapshot.st_mtime_ns, st_ctime_ns=snapshot.st_ctime_ns + 100_000)

    monkeypatch.setattr(files.os, "fstat", changed_clock)
    assert project.fingerprint(source) == {"size_bytes": 4, "sha256": hashlib.sha256(b"data").hexdigest()}
