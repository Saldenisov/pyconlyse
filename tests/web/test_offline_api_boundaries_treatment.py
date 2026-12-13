from importlib import import_module, util
import os
from pathlib import Path
from queue import SimpleQueue
import sys
from types import SimpleNamespace
from unittest.mock import Mock

from flask import Flask
import pytest


BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"


@pytest.fixture
def folder_api(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(BACKEND))
    monkeypatch.setenv("PYCONLYSE_TREATMENT_ROOT", str(tmp_path))
    monkeypatch.setenv("PYCONLYSE_ALLOWED_ROOT", str(tmp_path))
    monkeypatch.setenv("PYCONLYSE_TREATMENT_ROOT_BASE", str(tmp_path))
    return import_module("folder_api")


def test_unknown_platform_uses_user_local_default_and_parent_base(folder_api, monkeypatch, tmp_path):
    monkeypatch.setattr(folder_api, "platform", SimpleNamespace(system=lambda: "Linux"))
    monkeypatch.setattr(folder_api, "socket", SimpleNamespace(gethostname=lambda: "fixture"))
    monkeypatch.setattr(folder_api, "FALLBACK_ALLOWED_ROOT", tmp_path / "TreatmentData")
    monkeypatch.delenv("PYCONLYSE_TREATMENT_ROOT_BASE")

    assert folder_api.get_default_allowed_root() == str(tmp_path / "TreatmentData")
    assert folder_api.get_treatment_root_bases() == [str(tmp_path)]


def test_native_root_comparison_uses_path_components_and_rejects_mixed_drives(folder_api, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert folder_api._is_within_root("data/run", "data")
    assert not folder_api._is_within_root("data-neighbor", "data")
    assert not folder_api._is_within_root("X:/data/run", "Y:/data")


def test_smb_root_comparison_uses_share_and_path_components(folder_api, tmp_path):
    root = "smb://test.invalid/share/synthetic"
    assert folder_api._is_within_root("smb://test.invalid/share/synthetic/run", root)
    assert not folder_api._is_within_root("smb://test.invalid/share/synthetic-neighbor", root)
    assert not folder_api._is_within_root(str(tmp_path), root)
    assert not folder_api._is_within_root(root, str(tmp_path))


def test_unavailable_smb_and_local_roots_preserve_last_known_root(folder_api, tmp_path, monkeypatch):
    probe = Mock(return_value=False)
    monkeypatch.setattr(folder_api, "smb_isdir", probe)

    with pytest.raises(ValueError, match="Treatment root does not exist"):
        folder_api.set_allowed_root("smb://test.invalid/share/missing")
    probe.assert_called_once_with("smb://test.invalid/share/missing")

    with pytest.raises(ValueError, match="Treatment root does not exist"):
        folder_api.set_allowed_root(tmp_path / "disconnected")
    assert os.environ["PYCONLYSE_TREATMENT_ROOT"] == str(tmp_path)
    assert os.environ["PYCONLYSE_ALLOWED_ROOT"] == str(tmp_path)


def test_folder_index_exposes_nested_directories_and_requires_contents_argument(folder_api, tmp_path):
    child = tmp_path / "run"
    child.mkdir()
    (child / "frame.h5").write_bytes(b"synthetic fixture")
    app = Flask(__name__)
    app.register_blueprint(folder_api.folder_api)
    client = app.test_client()

    index = client.get("/api/folder-structure")
    assert index.status_code == 200
    assert index.get_json()["children"] == [
        {"name": "run", "path": str(child), "isFile": False, "children": []},
    ]

    missing = client.get("/api/folder-contents")
    assert missing.status_code == 400
    assert missing.get_json() == {"error": "Folder parameter is missing"}


def test_folder_scan_keeps_empty_node_when_directory_becomes_unreadable(
    folder_api, tmp_path, monkeypatch, capsys,
):
    scanner = Mock(side_effect=PermissionError("permission revoked"))
    monkeypatch.setattr(folder_api, "os", SimpleNamespace(path=os.path, scandir=scanner))

    assert folder_api.build_folder_tree(str(tmp_path)) == {
        "name": tmp_path.name, "path": str(tmp_path), "isFile": False, "children": [],
    }
    scanner.assert_called_once_with(str(tmp_path))
    assert "permission revoked" in capsys.readouterr().out


@pytest.fixture
def load_treatment_api(folder_api, monkeypatch, tmp_path):
    monkeypatch.setenv("PYCONLYSE_TREATMENT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("PYCONLYSE_TREATMENT_STATE_DB", raising=False)

    def load():
        spec = util.spec_from_file_location("offline_treatment_api", BACKEND / "treatment_api.py")
        module = util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
        return module

    return load


@pytest.mark.parametrize("saved_root_exists", [True, False], ids=["available", "removed"])
def test_treatment_startup_reports_unavailable_persisted_root(
    load_treatment_api, tmp_path, monkeypatch, saved_root_exists,
):
    database_path = tmp_path / "state.sqlite"
    repository = import_module("treatment_state_repository").TreatmentStateRepository(database_path)
    saved_root = tmp_path / "configured-root"
    if saved_root_exists:
        saved_root.mkdir()
    repository.save_setting("allowed_root", str(saved_root))
    monkeypatch.setenv("PYCONLYSE_TREATMENT_STATE_DB", str(database_path))

    api = load_treatment_api()
    app = Flask(__name__)
    app.register_blueprint(api.treatment_api)
    response = app.test_client().get("/api/treatment/session")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["session_persistence"] == "sqlite"
    assert payload["root_restore_error"] == ("" if saved_root_exists else "Treatment root does not exist")
    assert payload["allowed_root"] == str(saved_root if saved_root_exists else tmp_path)
    assert repository.get_setting("allowed_root") == str(saved_root)


def test_staged_conversion_requires_output_even_after_progress_completion(
    load_treatment_api, tmp_path, monkeypatch,
):
    api = load_treatment_api()
    source = tmp_path / "synthetic.his"
    target = tmp_path / "synthetic.h5"
    progress = SimpleQueue()

    def convert(source_arg, target_arg, *, progress_callback):
        assert (source_arg, target_arg) == (source, target)
        progress_callback(1, 1)
        return {"source_frames": 1}

    monkeypatch.setattr(api.treatment_service, "convert_file_to_h5", convert)

    with pytest.raises(ValueError, match="Compressed H5 was not created"):
        api._convert_staged_h5_worker("ABS", str(source), str(target), progress)

    assert progress.get_nowait() == ("ABS", 1, 1)
    assert not target.exists()


def test_inline_queue_worker_dispatches_only_requested_role(load_treatment_api, monkeypatch):
    api = load_treatment_api()
    job = {"paths": {"ABS": "synthetic-abs.his", "BASE": "synthetic-base.his"}}
    outcome = {"output_size_bytes": 125}
    convert = Mock(return_value=outcome)
    monkeypatch.setattr(api, "_queue_convert_to_job_h5", convert)
    progress = SimpleQueue()

    assert api._queue_convert_worker("BASE", job, "job-fixture", progress) == outcome
    convert.assert_called_once_with(job, "BASE", "job-fixture")
    assert progress.empty()
