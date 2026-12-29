"""Local dependencies for isolated Web route tests."""

import importlib
from pathlib import Path

import pytest


@pytest.fixture
def vd2_preview_backend(monkeypatch):
    # Route installation imports the plan module. Bind its dependencies
    # before preview tests replace the recording module with an axes stub.
    backend = Path(__file__).resolve().parents[2] / "web" / "backend"
    monkeypatch.syspath_prepend(str(backend))
    importlib.import_module("vd2_plan_reference")
