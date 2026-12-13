"""Verify checkout precedence and single-read receipt authentication."""

import hashlib
import sys
from pathlib import Path, PureWindowsPath

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import export_sup_live_display_map as display
import sup_static_evidence as evidence


def test_prefers_current_checkout_under_historical_dev_root(tmp_path, monkeypatch):
    development = tmp_path / "development"
    checkout = development / "alternate_checkout"
    archive = tmp_path / "archive"
    relative = Path("Supervision/example.json")
    local = checkout / relative
    historical_duplicate = archive / checkout.name / relative
    for path in (local, historical_duplicate):
        path.parent.mkdir(parents=True)
        path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(evidence, "REPO", checkout)
    monkeypatch.setattr(evidence, "HISTORICAL_DEV", PureWindowsPath(development))
    monkeypatch.setenv("PYCONLYSE_SUP_EVIDENCE_ROOT", str(archive))

    assert evidence.evidence_path(local) == local


@pytest.mark.parametrize("local_bytes", [b'{"altered": true}', None])
def test_original_requires_authenticated_checkout_receipt(tmp_path, monkeypatch, local_bytes):
    checkout = tmp_path / "checkout"
    archive = tmp_path / "archive"
    relative = Path("Supervision/analysis/lvkit_eval/parser_release_20261003/00.json")
    local = checkout / relative
    archived = archive / "pyconlyse" / relative
    contents = b'{"published": true}'
    archived.parent.mkdir(parents=True)
    archived.write_bytes(contents)
    monkeypatch.setattr(evidence, "REPO", checkout)
    monkeypatch.setenv("PYCONLYSE_SUP_EVIDENCE_ROOT", str(archive))
    monkeypatch.setattr(display, "RECEIPT", local)
    monkeypatch.setattr(display, "RECEIPT_SHA", hashlib.sha256(contents).hexdigest().upper())

    if local_bytes is None:
        assert evidence.evidence_path(local) == archived
        with pytest.raises(FileNotFoundError):
            display.original()
    else:
        local.parent.mkdir(parents=True)
        local.write_bytes(local_bytes)
        with pytest.raises(AssertionError, match="original source receipt changed"):
            display.original()


def test_receipt_is_parsed_from_authenticated_bytes(tmp_path, monkeypatch):
    path = tmp_path / "receipt.json"
    contents = b'{"published": true}'
    path.write_bytes(contents)
    original_read = Path.read_bytes

    def change_file_after_read(self):
        data = original_read(self)
        if self == path:
            self.write_bytes(b'{"altered": true}')
        return data

    monkeypatch.setattr(Path, "read_bytes", change_file_after_read)
    sha = hashlib.sha256(contents).hexdigest().upper()
    assert evidence.read_pinned_json(path, sha, "receipt changed") == {"published": True}
    assert original_read(path) == b'{"altered": true}'
