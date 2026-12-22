import base64
import io
from pathlib import Path
import sys
import wave

from flask import Flask
import h5py
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web" / "backend"))
from treatment_api import treatment_api
import vd2_project_manifest as project
from vd2_sample_notes import write_sample_notes


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PYCONLYSE_TREATMENT_ROOT", str(tmp_path))
    app = Flask(__name__)
    app.register_blueprint(treatment_api)
    return app.test_client()


def capture(tmp_path, phase="FLUORESCENCE", audio=True):
    path = tmp_path / "PS" / (phase + ".h5")
    path.parent.mkdir(exist_ok=True)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        stream.writeframes(bytes(1600))
    note = {"mime": "audio/wav", "data": base64.b64encode(buf.getvalue()).decode(),
            "transcript": "PS initial — проба"} if audio else None
    with h5py.File(path, "w") as file:
        group = file.create_group("metadata")
        group.attrs.update(phase=phase, status="completed", machine_before="{}")
        file.create_dataset("frames", data=np.arange(100))
        write_sample_notes(group, "Original", note)
    return path, note


def register(path, phase):
    manifest = path.parent.parent / project.MANIFEST_NAME
    item = {"status": "completed", "sample_description": "Original",
            "h5": {"path": "PS/" + path.name, **project.fingerprint(path)}}
    sample = {"name": "PS", "folder": "PS", "phases": {}, "description": "Original"}
    data = {"schema": project.SCHEMA, "version": 1, "project_id": "test",
            "samples": {"PS": sample}, "artifacts": {}}
    if phase == "PAIRED":
        sample["paired_runs"] = [dict(item, job_id="a"*32)]
    else:
        data["artifacts"]["id1"] = dict(item, phase=phase, sample="PS", id="id1")
        sample["phases"][phase] = "id1"
    project._write(manifest, data)
    return manifest


def read(client, path):
    return client.post("/api/treatment/sample-notes", json={"file_path": str(path)})


def save(client, path, revision, text):
    return client.post("/api/treatment/sample-description",
                       json={"file_path": str(path), "revision": revision, "description": text})


@pytest.mark.parametrize("phase", ["PAIRED", "FLUORESCENCE", "BASE"])
def test_edit_and_reopen(client, tmp_path, phase):
    path, voice = capture(tmp_path, phase)
    manifest = register(path, phase)
    response = read(client, path)
    assert response.status_code == 200, response.json
    notes = response.json["notes"]
    assert notes["description"] == "Original" and notes["voice"] == voice
    text = "Образец 2 • 中文 • référence"
    response = save(client, path, notes["revision"], text)
    assert response.status_code == 200, response.json
    reopened = read(client, path).json["notes"]
    assert reopened["description"] == text and reopened["voice"] == voice
    assert save(client, path, notes["revision"], "stale").status_code == 409
    data = project.load_manifest(manifest)
    sample = data["samples"]["PS"]
    record = sample["paired_runs"][0] if phase == "PAIRED" else data["artifacts"]["id1"]
    assert record["sample_description"] == sample["description"] == text
    assert Path(project.artifact_file(tmp_path, record)) == path
    with h5py.File(path) as file:
        np.testing.assert_array_equal(file["frames"][:], np.arange(100))
        assert file["metadata"].attrs["machine_before"] == "{}"


def test_no_audio_and_empty_description(client, tmp_path):
    path, _ = capture(tmp_path, "ABS", False)
    notes = read(client, path).json["notes"]
    assert not notes["voice"]
    assert save(client, path, notes["revision"], "x"*4001).status_code == 400
    assert save(client, path, notes["revision"], "").status_code == 200
    assert read(client, path).json["notes"]["description"] == ""


def test_reject_stale_manifest_and_restore_on_failure(client, tmp_path, monkeypatch):
    path, _ = capture(tmp_path)
    manifest = register(path, "FLUORESCENCE")
    previous = project.fingerprint(path)
    revision = read(client, path).json["notes"]["revision"]
    with monkeypatch.context() as context:
        def fail(*args):
            raise OSError("manifest locked")
        context.setattr(project, "_write", fail)
        assert save(client, path, revision, "wrong").status_code == 400
    assert project.fingerprint(path) == previous
    assert read(client, path).json["notes"]["description"] == "Original"
    data = project.load_manifest(manifest)
    data["artifacts"]["id1"]["h5"]["sha256"] = "0"*64
    project._write(manifest, data)
    assert save(client, path, revision, "other").status_code == 409
    assert project.fingerprint(path) == previous


def test_no_external_links_or_live_edits(client, tmp_path):
    path, _ = capture(tmp_path)
    with h5py.File(path, "r+") as file:
        file["metadata"].attrs["status"] = "recording"
        del file["metadata/voice_note"]
        file["metadata/voice_note"] = h5py.ExternalLink("missing.h5", "/voice")
    notes = read(client, path).json["notes"]
    assert notes["voice"] is None and notes["voice_error"] and notes["read_only"]
    assert save(client, path, notes["revision"], "wrong").status_code == 409
    assert read(client, tmp_path.parent / "outside.h5").status_code == 400
    assert read(client, tmp_path / "other.dat").status_code == 400


def test_require_session_for_private_notes(client, tmp_path, monkeypatch):
    path, _ = capture(tmp_path)
    client.application.config["PYCONLYSE_REQUIRE_WEB_LOGIN"] = True
    monkeypatch.setattr("auth.browser_session", lambda: None)
    assert read(client, path).status_code == 401
    assert save(client, path, "", "wrong").status_code == 401
    monkeypatch.setattr("auth.browser_session", lambda: {"sub": "operator"})
    assert read(client, path).status_code == 200


def test_protect_shared_bruit(client, tmp_path):
    path, _ = capture(tmp_path, "NOISE")
    manifest = register(path, "BRUIT")
    data = project.load_manifest(manifest)
    data["samples"]["PS"]["paired_runs"] = [{"bruit_artifact_id": "id1"}]
    project._write(manifest, data)
    notes = read(client, path).json["notes"]
    assert notes["voice"] and "Shared Bruit" in notes["read_only"]
    assert save(client, path, notes["revision"], "wrong").status_code == 409
