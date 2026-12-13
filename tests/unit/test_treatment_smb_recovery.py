"""Treatment file operations with an in-memory share and a deterministic clock."""

from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest


SHARE = "smb://files.invalid/data%20set"
ROOT = SHARE + "/run%201"
SOURCE = ROOT + "/base.H5"
TARGET = ROOT + "/result.dat"
UNC = r"\\files.invalid\data set\run 1"
CREDIT = "Request requires 3 credits but only 1 available"
LOCK = "sharing violation"


@pytest.fixture
def smb(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web/backend"))
    import treatment_network_path as paths

    client = Mock(spec=["path", "scandir", "open_file", "replace", "remove", "rename",
                        "register_session", "reset_connection_cache"])
    clock = Mock(spec=["sleep"])
    monkeypatch.setitem(sys.modules, "smbclient", client)
    monkeypatch.setattr(paths, "time", clock)
    for name in ("DOMAIN", "USERNAME", "PASSWORD"):
        monkeypatch.delenv(f"PYCONLYSE_SMB_{name}", raising=False)
    for setting, value in {
        "RETRIES": "2", "RETRY_DELAY": "0.25",
        "LOCK_RETRIES": "2", "LOCK_RETRY_DELAY": "1.25",
        "LOCAL_MAP": 'bad|=x|//host=bad|//host/share=|smb://files.invalid/data%20set="Z:\\local"',
    }.items():
        monkeypatch.setenv(f"PYCONLYSE_SMB_{setting}", value)
    return SimpleNamespace(paths=paths, client=client, sleep=clock.sleep)


def test_names_and_local_fallback_do_not_confuse_neighboring_shares(smb, monkeypatch):
    paths = smb.paths
    assert paths.smb_name(SHARE) == "data set"
    assert paths.smb_to_local_path(SHARE) == r"Z:\local"
    assert paths.smb_to_local_path(SOURCE) == r"Z:\local\run 1\base.H5"
    assert not paths.is_mapped_smb_path(SHARE + "2")
    assert not paths.smb_is_within(SOURCE, "smb://files.invalid/other")
    assert not paths.is_mapped_smb_path("smb://host")
    with pytest.raises(ValueError, match="empty"):
        paths.normalize_smb_path("//")
    with pytest.raises(ValueError, match="server and share"):
        paths.split_smb_path("smb:///folder")
    monkeypatch.setenv("PYCONLYSE_SMB_LOCAL_MAP", SHARE + "=/scratch")
    assert paths.smb_to_local_path(SOURCE) == str(Path("/scratch/run 1/base.H5").absolute())


def test_retry_settings_ignore_invalid_input_and_enforce_minima(smb, monkeypatch):
    for name, read, default, minimum in [
        ("RETRIES", smb.paths._smb_retry_count, 6, 1),
        ("RETRY_DELAY", smb.paths._smb_retry_delay, 0.5, 0.0),
        ("LOCK_RETRIES", smb.paths._smb_lock_retry_count, 15, 1),
        ("LOCK_RETRY_DELAY", smb.paths._smb_lock_retry_delay, 2.0, 0.0),
    ]:
        key = f"PYCONLYSE_SMB_{name}"
        monkeypatch.setenv(key, "invalid")
        assert read() == default
        monkeypatch.setenv(key, "-1")
        assert read() == minimum


@pytest.mark.parametrize("user, expected, raw, timeout", [
    ("operator", r"LAB\operator", "0", 1.0),
    ("operator@example.invalid", "operator@example.invalid", "bad", 8.0),
    (r"OTHER\operator", r"OTHER\operator", "3", 3.0),
])
def test_session_uses_explicit_domain_once(smb, monkeypatch, user, expected, raw, timeout):
    monkeypatch.setenv("PYCONLYSE_SMB_DOMAIN", "LAB")
    monkeypatch.setenv("PYCONLYSE_SMB_USERNAME", user)
    monkeypatch.setenv("PYCONLYSE_SMB_CONNECTION_TIMEOUT", raw)
    smb.client.open_file.return_value = BytesIO(b"metadata")
    with smb.paths.open_smb_treatment_file(SOURCE) as data:
        assert data.read() == b"metadata"
    smb.client.register_session.assert_called_once_with(
        "files.invalid", username=expected, password="", connection_timeout=timeout
    )
    smb.client.open_file.assert_called_once_with(UNC + r"\base.H5", mode="rb")


def test_missing_library_preserves_metadata_error_cause(smb, monkeypatch):
    monkeypatch.setitem(sys.modules, "smbclient", None)
    with pytest.raises(OSError, match="metadata inspection") as exc:
        smb.paths.open_smb_treatment_file(SOURCE)
    assert "smbprotocol" in str(exc.value.__cause__)


@pytest.mark.parametrize("method", ["isfile", "isdir"])
def test_probe_recovers_once_even_when_cache_reset_fails(smb, method):
    probe = getattr(smb.client.path, method)
    probe.side_effect = [OSError(CREDIT), False]
    smb.client.reset_connection_cache.side_effect = OSError("no cached connection")
    inspect = getattr(smb.paths, "smb_" + method)
    assert inspect(SOURCE) is False
    assert probe.call_args_list == [call(UNC + r"\base.H5")] * 2
    smb.client.reset_connection_cache.assert_called_once_with()
    smb.sleep.assert_called_once_with(0.25)
    with pytest.raises(ValueError, match="server and share"):
        inspect("smb://files.invalid")
    assert probe.call_count == 2
    probe.side_effect = OSError("read denied")
    with pytest.raises(ValueError, match="read denied") as captured:
        inspect(SOURCE)
    assert SOURCE in str(captured.value)
    assert probe.call_count == 3


def test_directory_listing_retains_entries_with_unavailable_sizes(smb):
    item = Mock()
    item.name = "base 1.h5"
    item.is_file.return_value = True
    item.is_dir.return_value = False
    item.stat.side_effect = OSError("missing size")
    smb.client.scandir.side_effect = [OSError(CREDIT), [item]]
    assert smb.paths.smb_listdir(ROOT) == [{
        "name": item.name, "path": ROOT + "/base%201.h5", "is_dir": False,
        "is_file": True, "size_bytes": 0,
    }]
    smb.sleep.assert_called_once_with(0.25)
    smb.client.scandir.side_effect = OSError("read denied")
    with pytest.raises(ValueError, match="read denied"):
        smb.paths.smb_listdir(ROOT)


@pytest.mark.parametrize("operation", ["upload", "download", "delete", "rename"])
@pytest.mark.parametrize("message, delay, resets", [(CREDIT, 0.5, 1), (LOCK, 1.25, 0)])
def test_retry_preserves_bytes_and_reports_cumulative_progress(
    smb, tmp_path, operation, message, delay, resets
):
    local = tmp_path / "input.h5"
    payload = b"x" * (1024 * 1024) + b"tail"
    progress = []
    error = OSError(message)
    if operation == "upload":
        local.write_bytes(payload)
        buffer = BytesIO()
        smb.client.open_file.side_effect = [error, nullcontext(buffer)]
        assert smb.paths.copy_local_file_to_smb(local, TARGET, progress.append) == len(payload)
        assert buffer.getvalue() == payload
        assert smb.client.open_file.call_args_list == [call(UNC + r"\result.dat", mode="wb")] * 2
    elif operation == "download":
        smb.client.open_file.side_effect = [error, BytesIO(payload)]
        assert smb.paths.copy_smb_file_to_local(SOURCE, local, progress.append) == len(payload)
        assert local.read_bytes() == payload
    elif operation == "delete":
        smb.client.remove.side_effect = [error, None]
        smb.paths.smb_remove(SOURCE)
        assert smb.client.remove.call_args_list == [call(UNC + r"\base.H5")] * 2
    else:
        smb.client.rename.side_effect = [error, None]
        smb.paths.smb_rename(SOURCE, TARGET)
        assert smb.client.rename.call_args_list == [call(UNC + r"\base.H5", UNC + r"\result.dat")] * 2
    assert progress == ([1024 * 1024, len(payload)] if operation in ("upload", "download") else [])
    smb.sleep.assert_called_once_with(delay)
    assert smb.client.reset_connection_cache.call_count == resets


@pytest.mark.parametrize("operation, method, label", [
    ("copy_local_file_to_smb", "open_file", "target file"),
    ("copy_smb_file_to_local", "open_file", "source file"),
    ("smb_remove", "remove", "delete target"),
    ("smb_rename", "rename", "rename target"),
])
@pytest.mark.parametrize("message, attempts", [(CREDIT, 2), (LOCK, 2), ("offline", 1)])
def test_exhausted_transfers_preserve_original_failure(
    smb, tmp_path, operation, method, label, message, attempts
):
    local = tmp_path / "sample"
    local.write_bytes(b"untouched")
    args = {
        "copy_local_file_to_smb": (local, SOURCE),
        "copy_smb_file_to_local": (SOURCE, local),
        "smb_remove": (SOURCE,),
        "smb_rename": (SOURCE, TARGET),
    }
    method_mock = getattr(smb.client, method)
    method_mock.side_effect = OSError(message)
    with pytest.raises(ValueError) as err:
        getattr(smb.paths, operation)(*args[operation])
    assert SOURCE in str(err.value)
    assert str(err.value.__cause__) == message
    if message == LOCK:
        assert f"{label} is locked by another process after 2 attempts" in str(err.value)
    assert method_mock.call_count == attempts
    assert smb.sleep.call_count == attempts - 1
    assert local.read_bytes() == b"untouched"


@pytest.mark.parametrize("operation", ["smb_remove", "smb_rename", "copy_local_file_to_smb", "copy_smb_file_to_local", "smb_listdir"])
def test_invalid_client_arguments_propagate_without_retry(smb, tmp_path, operation):
    local = tmp_path / "source"
    local.write_bytes(b"test")
    args = {
        "smb_remove": (SOURCE,),
        "smb_rename": (SOURCE, TARGET),
        "copy_local_file_to_smb": (local, SOURCE),
        "copy_smb_file_to_local": (SOURCE, local),
        "smb_listdir": (ROOT,),
    }
    for action in ("remove", "rename", "open_file", "scandir"):
        getattr(smb.client, action).side_effect = ValueError("invalid options")
    with pytest.raises(ValueError, match="^invalid options$"):
        getattr(smb.paths, operation)(*args[operation])
    smb.sleep.assert_not_called()


def test_atomic_replace_retries_only_publication(smb, tmp_path, monkeypatch):
    monkeypatch.setenv("PYCONLYSE_SMB_LOCK_RETRIES", "3")
    local = tmp_path / "input"
    local.write_bytes(b"abc")
    smb.client.replace.side_effect = [OSError(CREDIT), OSError(LOCK), None]
    smb.client.open_file.return_value = BytesIO()
    progress = []
    assert smb.paths.copy_local_file_to_smb_atomic(local, TARGET, progress.append) == 3
    assert progress == [3]
    smb.client.open_file.assert_called_once()
    temporary = smb.client.open_file.call_args.args[0]
    assert temporary.startswith(UNC + r"\~") and temporary.endswith(".tmp")
    assert smb.client.replace.call_args_list == [call(temporary, UNC + r"\result.dat")] * 3
    assert smb.sleep.call_args_list == [call(0.5), call(1.25)]
    smb.client.remove.assert_not_called()


def test_cleanup_failure_does_not_hide_primary_publication_error(smb, tmp_path):
    local = tmp_path / "input"
    local.write_bytes(b"new")
    smb.client.open_file.return_value = BytesIO()
    smb.client.replace.side_effect = OSError("publication failed")
    smb.client.remove.side_effect = OSError("could not clean up")
    with pytest.raises(ValueError, match="publication failed") as err:
        smb.paths.copy_local_file_to_smb_atomic(local, TARGET)
    assert str(err.value.__cause__) == "publication failed"
    smb.client.remove.assert_called_once_with(smb.client.open_file.call_args.args[0])
