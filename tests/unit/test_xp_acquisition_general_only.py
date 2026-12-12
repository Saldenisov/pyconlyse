"""General-only commissioning: no network or hardware writes in this suite."""

import hashlib
import json

import pytest
from legacy.xp_acq_agent.tests.test_acquisition_general_only import (
    GeneralOnlyConfigurationTests as GeneralOnlyConfigurationTests,
)
from legacy.xp_acq_agent.tests.test_acquisition_general_only import (
    GeneralOnlyTests as GeneralOnlyTests,
)

from tests.unit.xp_acquisition_fixtures import (
    _acquisition_package_source as _acquisition_package_source,
)


def test_package_profile_is_explicit_and_manifest_hashes_match(
    tmp_path, acquisition_package_source
):
    from tools.package_acquisition_runtime import build

    folder = tmp_path / "general_only"
    result = build(
        folder, root=acquisition_package_source, control_profile="general_only_test"
    )
    manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
    config = json.loads((folder / "config.acquisition.json").read_text("utf-8"))
    assert manifest["control_profile"] == config["control_profile"]
    assert config["control_profile"] == "general_only_test"
    assert manifest["general_stop_scope"] == "source_event_6_frames_13_to_16"
    assert result["auto_initialize"] is False
    assert manifest["secret_files_included"] is False
    for record in manifest["files"]:
        digest = hashlib.sha256((folder / record["path"]).read_bytes()).hexdigest()
        assert digest == record["sha256"]
    assert not any(".key" in record["path"] for record in manifest["files"])

    legacy = tmp_path / "legacy"
    build(legacy, root=acquisition_package_source)
    legacy_config = json.loads((legacy / "config.acquisition.json").read_text("utf-8"))
    assert legacy_config["control_profile"] == "legacy_full"
    assert legacy_config["bind_host"] == "127.0.0.1"
    assert legacy_config["focal_stop"]["resources_verified"] is False
    assert legacy_config["ht_shutdown"]["feedback_verified"] is False
    assert legacy_config["cooling_safety"]["polarity_verified"] is False
    assert legacy_config["key_file"] == "runtime/acquisition.key"
    assert not (legacy / legacy_config["key_file"]).exists()
    full_manifest = json.loads((legacy / "manifest.json").read_text("utf-8"))
    assert full_manifest["control_profile"] == "legacy_full"
    assert full_manifest["general_stop_scope"] == "source_event_6_all_17_frames"
    assert full_manifest["general_stop_includes_ht_supply_stop"] is False
    for record in full_manifest["files"]:
        digest = hashlib.sha256((legacy / record["path"]).read_bytes()).hexdigest()
        assert digest == record["sha256"]


def test_full_package_cannot_silently_inherit_general_only_source_configuration(
    tmp_path, acquisition_package_source
):
    from tools.package_acquisition_runtime import build

    source = acquisition_package_source / "legacy/xp_acq_agent"
    config_path = source / "config.acquisition.json"
    config = json.loads(config_path.read_text("utf-8"))
    config["control_profile"] = "general_only_test"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    full = tmp_path / "full_candidate"
    build(full, root=acquisition_package_source, control_profile="legacy_full")
    candidate = json.loads((full / "config.acquisition.json").read_text("utf-8"))
    assert candidate["control_profile"] == "legacy_full"
    assert candidate["focal_stop"]["resources_verified"] is False


def test_invalid_package_profile_creates_no_output(tmp_path):
    from tools.package_acquisition_runtime import build

    folder = tmp_path / "invalid"
    with pytest.raises(ValueError, match="Unknown acquisition control profile"):
        build(folder, control_profile="skip_checks")
    assert not folder.exists()
