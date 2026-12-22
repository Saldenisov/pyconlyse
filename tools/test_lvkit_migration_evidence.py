"""Use the same manifest verifier as other projects on the local evidence."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from build_lvkit_migration_manifest import manifest
from lvkit import cli
from scripts.refactor.pytest_network_guard import install_network_guard

ACQ = Path(os.environ.get("ELYSE_ACQ_EVIDENCE_ROOT", r"C:\dev\ELYSE-ACQ-analysis"))
TRANCON = Path(os.environ.get("TRANCON_EVIDENCE_ROOT", r"C:\dev\TRANCON"))


def test_lvkit_migration_evidence(tmp_path, monkeypatch, capsys):
    install_network_guard(monkeypatch)
    monkeypatch.setenv("LVKIT_CACHE_DIR", str(tmp_path / "cache"))
    path = tmp_path / "migration.json"
    path.write_text(
        json.dumps(manifest(ACQ.resolve(), TRANCON.resolve())), encoding="utf-8"
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "lvkit",
            "verify",
            str(path),
            "--load-mode",
            "none",
            "--no-auto-vilib",
            "--instrlib",
            str(ACQ / "source/10.20.30.10"),
            "--run-python",
        ],
    )
    exit_code = cli.main()
    checks = json.loads(capsys.readouterr().out)["checks"]
    assert exit_code == 0, checks
    assert len(checks) == 7
    assert [check["detail"] for check in checks if check["kind"] == "python"] == [
        "234 case(s)",
        "230 case(s)",
    ]
