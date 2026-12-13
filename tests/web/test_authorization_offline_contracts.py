"""Fail-closed hardware authorization with temporary policy data and fake I/O."""

import ctypes
import importlib
import io
import json
import stat
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from flask import Flask

from tests.web._hardware_authorization_test_support import (
    simulate_hardware_authorization_service_acl,
)


SUBJECT = "offline-reviewer"
ROLE = "fixture-observer"
ROUTE = "fixture.review"
ACTION = "fixture.record"
TARGETS = ({"device": "synthetic/unit", "command": "fixture"},)
SCALAR = {"type": "integer", "minimum": 1, "maximum": 3}
LABEL = {"type": "string", "min_length": 1, "max_length": 4, "pattern": "[A-Z]+"}
NONCE = "a" * 64


@pytest.fixture
def authorization(monkeypatch, tmp_path):
    backend = Path(__file__).resolve().parents[2] / "web" / "backend"
    monkeypatch.syspath_prepend(str(backend))
    module = importlib.import_module("hardware_authorization")
    monkeypatch.setattr(module, "_REPOSITORY_ROOT", tmp_path / "fake-repo")
    return module


def fixture_policy(schema=None):
    return {
        "version": 1,
        "subjects": {SUBJECT: {"roles": [ROLE]}},
        "roles": {ROLE: {ROUTE: [ACTION]}},
        "operations": [
            {
                "method": "POST",
                "route_id": ROUTE,
                "action": ACTION,
                "targets": list(TARGETS),
                "args": schema,
                "roles": [ROLE],
            },
        ],
    }


def save_policy(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def assert_denied(error, status, code):
    assert error.value.status_code == status
    assert error.value.code == code


@pytest.fixture
def synthetic_contract(authorization, monkeypatch, tmp_path):
    policy_dir = tmp_path / "policy"
    approvals = tmp_path / "approvals"
    consumed = tmp_path / "consumed"
    for directory in (policy_dir, approvals, consumed):
        directory.mkdir()
    path = save_policy(policy_dir / "policy.json", fixture_policy())
    simulate_hardware_authorization_service_acl(
        monkeypatch, policy_path=path, approval_dir=approvals, consumed_dir=consumed
    )
    monkeypatch.setattr(
        authorization,
        "_has_write_access",
        lambda path: authorization.os.access(path, authorization.os.W_OK),
    )
    settings = {
        "PYCONLYSE_HARDWARE_POLICY_PATH": str(path),
        "PYCONLYSE_HARDWARE_APPROVAL_DIR": str(approvals),
        "PYCONLYSE_HARDWARE_CONSUMED_DIR": str(consumed),
        "PYCONLYSE_ENFORCE_DEVICE_AUTH": "yes",
    }
    return authorization.AuthorizationConfig(
        path, approvals, consumed, strict=True
    ), settings


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (None, "is required"),
        ("policy.json", "must be absolute"),
        ("inside-repository", "must be outside the repository"),
    ],
)
def test_policy_configuration_requires_an_absolute_external_path(
    authorization, synthetic_contract, value, message
):
    config, settings = synthetic_contract
    key = "PYCONLYSE_HARDWARE_POLICY_PATH"
    if value is None:
        del settings[key]
    elif value == "inside-repository":
        settings[key] = str(authorization._REPOSITORY_ROOT / config.policy_path.name)
    else:
        settings[key] = value
    with pytest.raises(authorization.AuthorizationError, match=message) as error:
        authorization.authorization_config_from_environment(settings)
    assert_denied(error, 403, "hardware_not_authorized")


@pytest.mark.parametrize(
    ("key", "message"),
    [
        (
            "PYCONLYSE_HARDWARE_POLICY_PATH",
            "policy path must be an existing absolute file",
        ),
        ("PYCONLYSE_HARDWARE_APPROVAL_DIR", "Approval directory must be an existing"),
        ("PYCONLYSE_HARDWARE_CONSUMED_DIR", "Consumed directory must be a distinct"),
    ],
)
def test_missing_contract_paths_are_denied(
    authorization, synthetic_contract, tmp_path, key, message
):
    _, settings = synthetic_contract
    settings[key] = str(tmp_path / "absent")
    with pytest.raises(authorization.AuthorizationError, match=message) as error:
        authorization.authorization_config_from_environment(settings)
    assert_denied(error, 403, "hardware_not_authorized")


def test_consumed_directory_cannot_be_the_approval_directory(
    authorization, synthetic_contract
):
    _, settings = synthetic_contract
    settings["PYCONLYSE_HARDWARE_CONSUMED_DIR"] = settings[
        "PYCONLYSE_HARDWARE_APPROVAL_DIR"
    ]
    with pytest.raises(
        authorization.AuthorizationError, match="Consumed directory must be a distinct"
    ) as error:
        authorization.authorization_config_from_environment(settings)
    assert_denied(error, 403, "hardware_not_authorized")


def test_approval_directory_enumeration_failure_is_denied(
    authorization, synthetic_contract, monkeypatch
):
    config, settings = synthetic_contract
    original = Path.iterdir

    def denied_directory(directory):
        if directory == config.approval_dir:
            raise OSError("synthetic directory read failure")
        return original(directory)

    monkeypatch.setattr(Path, "iterdir", denied_directory)
    with pytest.raises(
        authorization.AuthorizationError, match="Approval directory is invalid"
    ) as error:
        authorization.authorization_config_from_environment(settings)
    assert_denied(error, 403, "hardware_not_authorized")
    assert isinstance(error.value.__cause__, OSError)


def test_posix_positive_service_access_is_treated_as_writable(
    authorization, monkeypatch, tmp_path
):
    fake_os = SimpleNamespace(name="posix", W_OK=2, access=Mock(return_value=True))
    monkeypatch.setattr(authorization, "os", fake_os)
    assert authorization._has_write_access(tmp_path) is True
    fake_os.access.assert_called_once_with(tmp_path, fake_os.W_OK)


@pytest.mark.parametrize(("last_error", "writable"), [(5, False), (32, True)])
def test_windows_acl_probe_only_treats_access_denied_as_readonly(
    authorization, monkeypatch, tmp_path, last_error, writable
):
    fake_os = SimpleNamespace(name="nt", W_OK=2, access=Mock(return_value=True))
    kernel = Mock()
    kernel.CreateFileW.return_value = None
    monkeypatch.setattr(authorization, "os", fake_os)
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=kernel), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error, raising=False)

    assert authorization._has_write_access(tmp_path) is writable
    kernel.CreateFileW.assert_called_once()
    kernel.CloseHandle.assert_not_called()


def test_repository_local_policy_and_directory_are_not_external(authorization):
    assert authorization._is_external_directory(authorization._REPOSITORY_ROOT) is False
    assert (
        authorization._is_external_file(authorization._REPOSITORY_ROOT / "fixture.json")
        is False
    )


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"roles": []}, "must define roles and operations"),
        (
            {"subjects": {SUBJECT: {"roles": ["missing-role"]}}},
            "subjects must define known",
        ),
        ({"subjects": {}, "roles": {ROLE: []}}, "policy roles are invalid"),
        ({"roles": {ROLE: {ROUTE: []}}}, "policy permissions are invalid"),
        ({"starter_servers": []}, "starter mapping is invalid"),
        ({"starter_servers": {"fixture": "unqualified"}}, "starter mapping is invalid"),
        ({"operations": [None]}, "operation must be an object"),
    ],
)
def test_malformed_policy_sections_are_rejected(
    authorization, tmp_path, updates, message
):
    path = save_policy(tmp_path / "policy.json", {**fixture_policy(), **updates})
    with pytest.raises(authorization.AuthorizationError, match=message) as error:
        authorization.load_policy(path, strict=True)
    assert_denied(error, 403, "hardware_not_authorized")


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"debug": True}, "operation contains unknown fields"),
        ({"method": "GET"}, "operation identifiers are invalid"),
        ({"targets": []}, "policy targets are invalid"),
        ({"targets": [{"device": "synthetic/unit"}]}, "policy targets are invalid"),
        ({"roles": ["missing-role"]}, "operation roles are invalid"),
    ],
)
def test_malformed_operation_entries_are_rejected(
    authorization, tmp_path, updates, message
):
    policy = fixture_policy()
    policy["operations"][0].update(updates)
    path = save_policy(tmp_path / "policy.json", policy)
    with pytest.raises(authorization.AuthorizationError, match=message) as error:
        authorization.load_policy(path, strict=True)
    assert_denied(error, 403, "hardware_not_authorized")


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("incomplete", "operation is incomplete"),
        ("duplicate", "ambiguous duplicate operations"),
    ],
)
def test_operation_permissions_must_be_unambiguous(
    authorization, tmp_path, failure, message
):
    policy = fixture_policy()
    if failure == "incomplete":
        del policy["operations"][0]["args"]
    else:
        policy["operations"].append({**policy["operations"][0], "args": SCALAR})
    path = save_policy(tmp_path / "policy.json", policy)
    with pytest.raises(authorization.AuthorizationError, match=message) as error:
        authorization.load_policy(path, strict=True)
    assert_denied(error, 403, "hardware_not_authorized")


def closed_object(properties, **fields):
    return {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
        **fields,
    }


def bounded_array(items, minimum=1, maximum=2):
    return {"type": "array", "items": items, "min_items": minimum, "max_items": maximum}


BOOLEAN = {"type": "boolean"}
ENUM = {"type": "string", "enum": ["stopped", "held"]}


@pytest.mark.parametrize(
    ("schema", "message"),
    [
        ([], "argument schema must be an object"),
        ({"setting": SCALAR}, "argument schema must declare type"),
        ({"type": "unknown"}, "Unsupported hardware argument schema type"),
        (closed_object({}, unknown=True), "Object schema contains unknown fields"),
        ({"type": "object", "properties": {}}, "Object schemas must be closed"),
        (closed_object({"": SCALAR}), "Object schema properties are invalid"),
        (
            closed_object({"count": SCALAR}, required=["absent"]),
            "Object schema required keys are invalid",
        ),
        (
            {**bounded_array(SCALAR), "unknown": True},
            "Array schema contains unknown fields",
        ),
        ({"type": "array", "items": SCALAR}, "Array schemas require bounded items"),
        (bounded_array(SCALAR, maximum=4097), "Array schema bounds are invalid"),
        ({**SCALAR, "unknown": 2}, "Numeric schema contains unknown fields"),
        ({"type": "number", "minimum": 0}, "Numeric schemas require finite bounds"),
        (
            {"type": "integer", "minimum": 2, "maximum": 1},
            "Numeric schema bounds are invalid",
        ),
        ({**ENUM, "unknown": True}, "String schema contains unknown fields"),
        (
            {"type": "string", "enum": ["held", "held"]},
            "String schemas require a non-empty enumeration",
        ),
        ({"type": "string", "min_length": 1}, "String schema bounds are invalid"),
        ({**LABEL, "pattern": ""}, "String schema pattern is invalid"),
        ({**LABEL, "pattern": "["}, "String schema pattern is invalid"),
        ({**BOOLEAN, "unknown": 1}, "Boolean schema contains unknown fields"),
    ],
)
def test_strict_schema_rejects_malformed_contracts(
    authorization, tmp_path, schema, message
):
    path = save_policy(tmp_path / "policy.json", fixture_policy(schema))
    with pytest.raises(authorization.AuthorizationError, match=message) as error:
        authorization.load_policy(path, strict=True)
    assert_denied(error, 403, "hardware_not_authorized")


@pytest.mark.parametrize(
    "schema",
    [
        None,
        {"kind": "none"},
        closed_object(
            {
                "counts": bounded_array(SCALAR),
                "mode": ENUM,
                "tag": LABEL,
                "flag": BOOLEAN,
            }
        ),
        {"type": "array", "items": {"type": "number"}},
        {
            "old_count": {"type": "number"},
            "old_values": {"type": "array", "items": BOOLEAN},
        },
    ],
)
def test_legacy_and_bounded_schemas_round_trip(authorization, tmp_path, schema):
    policy = fixture_policy(schema)
    path = save_policy(tmp_path / "policy.json", policy)
    assert authorization.load_policy(path) == policy


@pytest.mark.parametrize(
    ("schema", "value", "expected"),
    [
        (None, None, None),
        ({"flag": BOOLEAN}, {"flag": False}, {"flag": False}),
        (
            closed_object(
                {"counts": bounded_array(SCALAR), "label": LABEL}, required=["counts"]
            ),
            {"counts": [1, 3]},
            {"counts": [1, 3]},
        ),
        (
            bounded_array({"type": "number", "minimum": 0, "maximum": 2}),
            [0, 2],
            [0.0, 2.0],
        ),
        (ENUM, "held", "held"),
        (LABEL, "AB", "AB"),
        (SCALAR, 3, 3),
        (BOOLEAN, True, True),
    ],
)
def test_schema_normalization_keeps_only_declared_values(
    authorization, schema, value, expected
):
    strict = schema != {"flag": BOOLEAN}
    actual = authorization._normalize_args(value, schema, strict=strict)
    assert actual == expected
    assert json.dumps(actual) == json.dumps(expected)


@pytest.mark.parametrize(
    ("schema", "value", "message"),
    [
        (None, True, "accepts no arguments"),
        ([], None, "Invalid hardware argument schema"),
        ({"flag": BOOLEAN}, {"other": True}, "exactly the approved keys"),
        (closed_object({"flag": BOOLEAN}), {}, "exactly the approved keys"),
        (
            closed_object({"flag": BOOLEAN}),
            {"flag": False, "extra": False},
            "exactly the approved keys",
        ),
        (bounded_array(SCALAR), [], "array is outside approved bounds"),
        (bounded_array(SCALAR), [1, 2, 3], "array is outside approved bounds"),
        (BOOLEAN, 1, "must be boolean"),
        (LABEL, 1, "string argument is not approved"),
        (ENUM, "other", "string argument is not approved"),
        (LABEL, "ABCDE", "string argument is not approved"),
        (LABEL, "a", "string argument is not approved"),
        (SCALAR, True, "integer argument is outside approved bounds"),
        (SCALAR, 4, "integer argument is outside approved bounds"),
        (
            {"type": "number"},
            float("inf"),
            "number argument is outside approved bounds",
        ),
    ],
)
def test_schema_mismatches_are_rejected_at_argument_boundary(
    authorization, schema, value, message
):
    with pytest.raises(authorization.AuthorizationError, match=message) as error:
        authorization._normalize_args(value, schema, strict=True)
    assert_denied(error, 409, "hardware_approval_invalid")


@pytest.mark.parametrize(
    ("revision", "role"),
    [
        ({"method": "DELETE"}, ROLE),
        ({"targets": ({"device": "synthetic/other", "command": "fixture"},)}, ROLE),
        ({}, "other-role"),
    ],
)
def test_mismatched_policy_does_not_consume_or_call_callback(
    authorization, synthetic_contract, monkeypatch, revision, role
):
    config, _ = synthetic_contract
    operation = authorization.Operation("POST", ROUTE, ACTION, TARGETS, None)
    consume = Mock()
    callback = Mock()
    monkeypatch.setattr(authorization, "consume_approval", consume)
    with pytest.raises(
        authorization.AuthorizationError, match="action is not authorized"
    ) as error:
        authorization.authorize_operation(
            config,
            subject=SUBJECT,
            role=role,
            operation=replace(operation, **revision),
            nonce=None,
            before_side_effect=callback,
        )
    assert_denied(error, 403, "hardware_not_authorized")
    consume.assert_not_called()
    callback.assert_not_called()


def test_operation_lists_cannot_replace_route_permissions(
    authorization, synthetic_contract
):
    config, _ = synthetic_contract
    policy = fixture_policy()
    policy["roles"] = {ROLE: {}}
    save_policy(config.policy_path, policy)
    operation = authorization.Operation("POST", ROUTE, ACTION, TARGETS, None)
    with pytest.raises(
        authorization.AuthorizationError, match="action is not authorized"
    ) as error:
        authorization.authorize_operation(
            config, subject=SUBJECT, role=ROLE, operation=operation, nonce=None
        )
    assert_denied(error, 403, "hardware_not_authorized")


@pytest.mark.parametrize("value", [object(), {"count": float("nan")}])
def test_canonical_authorization_requires_finite_json(authorization, value):
    with pytest.raises(
        authorization.AuthorizationError, match="must be finite JSON"
    ) as error:
        authorization._canonical(value)
    assert_denied(error, 409, "hardware_approval_invalid")


@pytest.mark.parametrize(
    ("descriptor_inode", "raw", "message"),
    [
        (2, b"{}", "invalid authorization file"),
        (1, b'{"a":1}', "authorization file is too large"),
    ],
)
def test_file_races_do_not_bypass_identity_or_length_checks(
    authorization, monkeypatch, tmp_path, descriptor_inode, raw, message
):
    path = tmp_path / "synthetic.json"
    initial = SimpleNamespace(st_mode=stat.S_IFREG, st_dev=1, st_ino=1, st_size=2)
    opened = SimpleNamespace(
        st_mode=stat.S_IFREG, st_dev=1, st_ino=descriptor_inode, st_size=2
    )
    fake_os = SimpleNamespace(
        O_RDONLY=0,
        lstat=Mock(return_value=initial),
        open=Mock(return_value=4),
        fstat=Mock(return_value=opened),
        fdopen=Mock(return_value=io.BytesIO(raw)),
        close=Mock(),
    )
    monkeypatch.setattr(authorization, "_MAX_AUTH_JSON_BYTES", 3)
    monkeypatch.setattr(authorization, "os", fake_os)
    with pytest.raises(ValueError, match=message):
        authorization._read_regular_json(path)
    if descriptor_inode == 2:
        fake_os.fdopen.assert_not_called()
        fake_os.close.assert_called_once_with(4)
    else:
        fake_os.fdopen.assert_called_once_with(4, "rb")
        assert fake_os.fdopen.return_value.closed


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("nonce", "nonce is invalid"),
        ("document", "must be an object"),
        ("time-type", "time is invalid"),
        ("time-format", "time is invalid"),
    ],
)
def test_approval_validation_rejects_invalid_input(
    authorization, synthetic_contract, problem, message
):
    config, _ = synthetic_contract
    with pytest.raises(authorization.AuthorizationError, match=message) as error:
        if problem == "nonce":
            authorization._load_approval(config, "invalid-nonce")
        elif problem == "document":
            save_policy(config.approval_dir / f"{NONCE}.json", [])
            authorization._load_approval(config, NONCE)
        else:
            authorization._approval_time(
                123 if problem == "time-type" else "not-a-timestamp"
            )
    assert_denied(error, 409, "hardware_approval_invalid")
    assert list(config.consumed_dir.iterdir()) == []


def test_existing_consumption_marker_is_reported_as_already_used(
    authorization, synthetic_contract, monkeypatch
):
    config, _ = synthetic_contract
    write = Mock(side_effect=FileExistsError("synthetic marker exists"))
    monkeypatch.setattr(authorization, "_write_and_sync_consumption_marker", write)
    with pytest.raises(authorization.AuthorizationError, match="already used") as error:
        authorization.consume_approval(config, NONCE)
    assert_denied(error, 409, "hardware_approval_invalid")
    write.assert_called_once_with(
        config.consumed_dir / f"{NONCE}.used", config.consumed_dir, NONCE
    )


def test_partial_windows_marker_write_closes_handle_without_flushing(
    authorization, monkeypatch, tmp_path
):
    def short_write(_handle, _buffer, size, written, _overlapped):
        written._obj.value = size - 1
        return True

    kernel = Mock()
    kernel.CreateFileW.return_value = 20
    kernel.WriteFile.side_effect = short_write
    kernel.CloseHandle.return_value = True
    monkeypatch.setattr(authorization, "_windows_kernel32", lambda: kernel)
    marker = tmp_path / "synthetic.used"
    with pytest.raises(
        OSError, match="Unable to write complete hardware approval marker"
    ):
        authorization._write_and_sync_windows_consumption_marker(marker, "test")
    kernel.FlushFileBuffers.assert_not_called()
    kernel.CloseHandle.assert_called_once_with(20)
    assert not marker.exists()


@pytest.mark.parametrize("write_sizes", [[2, 3], [0]])
def test_posix_marker_sync_uses_exclusive_open_and_never_completes_after_a_short_failure(
    authorization, monkeypatch, tmp_path, write_sizes
):
    marker = tmp_path / "synthetic.used"
    operations = Mock()
    fake_os = SimpleNamespace(
        O_WRONLY=1,
        O_CREAT=2,
        O_EXCL=4,
        O_RDONLY=8,
        O_DIRECTORY=16,
        open=operations.open,
        write=operations.write,
        fsync=operations.fsync,
        close=operations.close,
    )
    operations.open.side_effect = [20, 21]
    operations.write.side_effect = write_sizes
    monkeypatch.setattr(authorization, "os", fake_os)
    monkeypatch.setattr(authorization, "_is_windows", lambda: False)

    if write_sizes == [0]:
        with pytest.raises(OSError, match="Unable to write hardware approval marker"):
            authorization._write_and_sync_consumption_marker(marker, tmp_path, "test")
        assert operations.mock_calls == [
            call.open(str(marker), 7, 0o600),
            call.write(20, b"test\n"),
            call.close(20),
        ]
    else:
        authorization._write_and_sync_consumption_marker(marker, tmp_path, "test")
        assert operations.mock_calls == [
            call.open(str(marker), 7, 0o600),
            call.write(20, b"test\n"),
            call.write(20, b"st\n"),
            call.fsync(20),
            call.close(20),
            call.open(str(tmp_path), 24),
            call.fsync(21),
            call.close(21),
        ]
    assert not marker.exists()


@pytest.mark.parametrize(
    ("server", "mapping", "starter"),
    [
        (
            "fixture-node",
            {"fixture-node": "tango/admin/synthetic"},
            "tango/admin/synthetic",
        ),
        ("fixture-node", [], None),
        ("fixture-node", {"other-fixture": "tango/admin/synthetic"}, None),
        (" ", {}, None),
    ],
)
def test_reading_trusted_starter_mapping_is_exact_and_fail_closed(
    authorization, server, mapping, starter
):
    policy = {"starter_servers": mapping}
    if starter is None:
        with pytest.raises(authorization.AuthorizationError) as error:
            authorization.trusted_starter_for_server(policy, server)
        assert_denied(error, 403, "hardware_not_authorized")
    else:
        assert authorization.trusted_starter_for_server(policy, server) == starter


@pytest.mark.parametrize(
    ("required", "subject", "status", "code"),
    [
        ("yes", SUBJECT, None, None),
        (True, "", 403, "hardware_not_authorized"),
        (True, "absent-subject", 403, "hardware_not_authorized"),
        (True, SUBJECT, 428, "hardware_approval_required"),
    ],
)
def test_runtime_requires_boolean_mode_known_subject_and_approval(
    authorization, synthetic_contract, monkeypatch, required, subject, status, code
):
    _, settings = synthetic_contract
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    operation = authorization.Operation("POST", ROUTE, ACTION, TARGETS, None)
    consume = Mock()
    monkeypatch.setattr(authorization, "consume_approval", consume)
    if status is None:
        with pytest.raises(TypeError, match="Explicit Boolean"):
            authorization.authorize_runtime_operation(
                operation, None, subject=subject, required=required
            )
    else:
        with pytest.raises(authorization.AuthorizationError) as error:
            authorization.authorize_runtime_operation(
                operation, None, subject=subject, required=required
            )
        assert_denied(error, status, code)
    consume.assert_not_called()


def test_runtime_cannot_use_an_approval_role_unassigned_to_the_subject(
    authorization, synthetic_contract, monkeypatch
):
    config, settings = synthetic_contract
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    load_approval = Mock(return_value={"role": "unassigned-fixture-role"})
    authorize = Mock()
    monkeypatch.setattr(authorization, "_load_approval", load_approval)
    monkeypatch.setattr(authorization, "authorize_operation", authorize)
    operation = authorization.Operation("POST", ROUTE, ACTION, TARGETS, None)
    with pytest.raises(
        authorization.AuthorizationError, match="action is not authorized"
    ) as error:
        authorization.authorize_runtime_operation(operation, NONCE, subject=SUBJECT)
    assert_denied(error, 403, "hardware_not_authorized")
    load_approval.assert_called_once_with(
        replace(config, require_readonly_approvals=True), NONCE
    )
    authorize.assert_not_called()


@pytest.mark.parametrize("raw", ["[]", '{"unexpected":true}', '{"fixture":'])
def test_invalid_http_wrappers_are_denied_before_the_runtime_gate(
    authorization, monkeypatch, raw
):
    app = Flask(__name__)
    monkeypatch.setattr(authorization, "authorization_required", lambda: True)
    runtime = Mock()
    monkeypatch.setattr(authorization, "authorize_runtime_operation", runtime)
    with app.test_request_context("/fixture", method="POST", data=raw):
        response, status = authorization.require_http_hardware(
            ACTION, TARGETS, None, route_id=ROUTE, wrapper_fields={"fixture"}
        )
    assert status == 409
    assert response.get_json()["code"] == "hardware_approval_invalid"
    runtime.assert_not_called()


def test_http_gate_preserves_runtime_denial_status_and_code(authorization, monkeypatch):
    app = Flask(__name__)
    monkeypatch.setattr(authorization, "authorization_required", lambda: True)
    denied = authorization.AuthorizationError(
        403, "hardware_not_authorized", "Synthetic denial"
    )
    runtime = Mock(side_effect=denied)
    monkeypatch.setattr(authorization, "authorize_runtime_operation", runtime)
    with app.test_request_context("/fixture", method="POST"):
        response, status = authorization.require_http_hardware(
            ACTION, TARGETS, None, route_id=ROUTE
        )
    assert status == 403
    assert response.get_json() == {
        "success": False,
        "error": "Synthetic denial",
        "code": "hardware_not_authorized",
    }
    runtime.assert_called_once()


def test_valid_http_wrapper_passes_only_the_server_derived_operation(
    authorization, monkeypatch
):
    app = Flask(__name__)
    monkeypatch.setattr(authorization, "authorization_required", lambda: True)
    runtime = Mock()
    monkeypatch.setattr(authorization, "authorize_runtime_operation", runtime)
    with app.test_request_context("/fixture", method="POST", data='{"fixture":true}'):
        assert (
            authorization.require_http_hardware(
                ACTION,
                TARGETS,
                {"from_server": True},
                route_id=ROUTE,
                wrapper_fields={"fixture"},
            )
            is None
        )
    runtime.assert_called_once_with(
        authorization.Operation("POST", ROUTE, ACTION, TARGETS, {"from_server": True}),
        None,
    )
