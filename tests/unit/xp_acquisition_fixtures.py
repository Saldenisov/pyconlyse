"""Isolated package inputs for the XP acquisition tests."""

import shutil
from pathlib import Path

import pytest


@pytest.fixture(name="acquisition_package_source")
def _acquisition_package_source(tmp_path):
    return stage_acquisition_source(tmp_path)


def stage_acquisition_source(tmp_path):
    """Stage allowlisted inputs and the loopback example for cold packaging."""
    from tools.package_acquisition_runtime import DATA, MODULES

    relative_root = Path("legacy/xp_acq_agent")
    original = Path(__file__).resolve().parents[2] / relative_root
    root = tmp_path / "source_root"
    source = root / relative_root
    paths = [Path("acquisition_server.pyw")]
    paths += [Path("elyse_agent") / name for name in MODULES]
    paths += [Path("data") / name for name in DATA]
    for relative in paths:
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original / relative, target)
    shutil.copyfile(
        original / "config.acquisition.example.json",
        source / "config.acquisition.json",
    )
    return root
