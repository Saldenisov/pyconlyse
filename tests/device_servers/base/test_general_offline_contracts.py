"""Offline contracts for device metadata, power monitoring, and archive fallbacks."""

import ast
import importlib.util
import json
import sys
import threading
import types
import zlib
from datetime import datetime
from unittest.mock import Mock, call

import numpy as np
import pytest


@pytest.fixture
def general(monkeypatch, tmp_path):
    # The test-level Tango stub is installed before importing the device module.
    monkeypatch.setenv("PYCONLYSE_GLOBAL_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.delenv("DISABLE_ARCHIVE", raising=False)
    monkeypatch.delenv("ARCHIVE_TIMEOUT_SECONDS", raising=False)
    from DeviceServers.base import general

    monkeypatch.setattr(general, "GLOBAL_SETTINGS", general.CONFIG_DEFAULTS.copy())
    return general


@pytest.fixture
def device(general):
    class OfflineDevice(general.DS_General):
        _version_ = "1.2"
        _model_ = "Fixture"

    device = OfflineDevice()
    device._name = "test/general/device"
    device.device_id = "17"
    device.friendly_name = "Offline device"
    device._comment = "ready"
    device._uri = b"fixture"
    device.orders = {}
    device.archive_state = {}
    device.previous_archive_state = {}
    device.set_change_event = Mock()
    device.set_archive_event = Mock()
    device.push_change_event = Mock()
    device.push_archive_event = Mock()
    return device


def test_metadata_attributes_reflect_device_properties(general, device):
    assert device.read_info_ds() == (
        "info_ds",
        {
            "manufacturer": "OfflineDevice",
            "model": "Fixture",
            "version_number": "1.2",
            "device_id": "17",
        },
    )
    device.write_always_on_value(1)
    device.write_device_friendly_name("Renamed")
    device.comment = "operator note"
    assert device.always_on_value() == 1
    assert device.device_friendly_name() == "Renamed"
    assert device.comment == device.last_comment() == "operator note"
    assert device.uri() == b"fixture"
    assert device.hardware_lifecycle_status() == "not initialised"
    device.device_id = ""
    assert device.device_name == "Device Renamed"
    device.friendly_name = None
    assert device.device_name == "Device Unknown OfflineDevice"
    with pytest.raises(NotImplementedError):
        _ = general.DS_General()._version_
    with pytest.raises(NotImplementedError):
        _ = general.DS_General()._model_


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (object(), "must be JSON or a legacy Python literal"),
        ("  ", "cannot be empty"),
        ({(1, 2): "value"}, "unsupported key type tuple"),
    ],
)
def test_invalid_config_reports_the_data_problem(general, raw, message):
    with pytest.raises(general.ConfigurationError, match=message):
        general.parse_structured_config(raw, name="fixture")


def test_legacy_config_keeps_nested_tuples(general):
    assert general.parse_structured_config("('axis', {'limits': (-2, 4)})") == (
        "axis",
        {"limits": (-2, 4)},
    )


def test_change_only_status_events_and_warning_fallback(
    general, device, monkeypatch, capsys
):
    set_status = Mock()
    monkeypatch.setattr(general.Device, "set_status", set_status, raising=False)

    device._configure_tracking_events()
    device.set_status(123)
    device.set_status("123")
    device.set_status("idle")

    assert device.set_archive_event.call_args_list == [
        call(name, True, False) for name in device._TRACKING_EVENT_ATTRIBUTES
    ]
    assert set_status.call_args_list == [
        call(device, "123"),
        call(device, "123"),
        call(device, "idle"),
    ]
    assert device.push_change_event.call_args_list == [
        call("Status", "123"),
        call("Status", "idle"),
    ]
    assert (
        device.push_archive_event.call_args_list
        == device.push_change_event.call_args_list
    )

    device.warn_stream = Mock(side_effect=RuntimeError("logging unavailable"))
    device.info_stream = Mock()
    device.warn("operator note", printing=True)

    device.info_stream.assert_called_once_with("WARNING: operator note")
    assert device.last_comment() == "operator note"
    assert capsys.readouterr().out == "operator note\n"


@pytest.mark.parametrize(
    ("settings", "expected_timeout"),
    [
        ('{"DISABLE_ARCHIVE": "true", "ARCHIVE_TIMEOUT_SECONDS": "broken"}', 5),
        ('{"DISABLE_ARCHIVE": true, "ARCHIVE_TIMEOUT_SECONDS": 9}', 9),
    ],
)
def test_global_settings_keep_defaults_for_invalid_file_values(
    general, device, tmp_path, settings, expected_timeout
):
    path = tmp_path / "settings.json"
    path.write_text(settings, encoding="utf-8")
    assert device.get_global_config_path() == str(path)
    assert device.reload_global_variables() == (
        f"Reloaded from: {path}\nDISABLE_ARCHIVE=True\nARCHIVE_TIMEOUT_SECONDS={expected_timeout}"
    )
    path.write_text("{", encoding="utf-8")
    assert device.reload_global_variables().startswith(f"Reloaded from: {path}\n")
    assert device.get_global_variable("archive_timeout_seconds") == str(
        expected_timeout
    )


@pytest.mark.parametrize("timeout", ["17", "bad timeout"])
def test_environment_overrides_apply_at_import_and_reload(
    general, monkeypatch, tmp_path, timeout
):
    path = tmp_path / "settings.json"
    path.write_text(
        '{"DISABLE_ARCHIVE": false, "ARCHIVE_TIMEOUT_SECONDS": 9}', encoding="utf-8"
    )
    monkeypatch.setenv("DISABLE_ARCHIVE", "on")
    monkeypatch.setenv("ARCHIVE_TIMEOUT_SECONDS", timeout)

    spec = importlib.util.spec_from_file_location(
        "offline_general_settings", general.__file__
    )
    imported = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, imported)
    spec.loader.exec_module(imported)

    expected_timeout = 17 if timeout == "17" else 9
    expected = {"DISABLE_ARCHIVE": True, "ARCHIVE_TIMEOUT_SECONDS": expected_timeout}
    assert imported.GLOBAL_SETTINGS == expected
    assert (
        imported.DS_General()
        .reload_global_variables()
        .endswith(f"DISABLE_ARCHIVE=True\nARCHIVE_TIMEOUT_SECONDS={expected_timeout}")
    )


def test_settings_save_reports_blocked_parent_and_only_persists_supported_keys(
    general, device, monkeypatch, tmp_path
):
    general.GLOBAL_SETTINGS.update(
        DISABLE_ARCHIVE=True, ARCHIVE_TIMEOUT_SECONDS=11, EXTRA="ignored"
    )
    path = tmp_path / "new-parent" / "settings.json"
    monkeypatch.setenv("PYCONLYSE_GLOBAL_CONFIG", str(path))

    assert device.save_global_variables() == f"Saved to: {path}"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "DISABLE_ARCHIVE": True,
        "ARCHIVE_TIMEOUT_SECONDS": 11,
    }
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("unchanged", encoding="utf-8")
    failed_path = blocked / "settings.json"
    monkeypatch.setenv("PYCONLYSE_GLOBAL_CONFIG", str(failed_path))

    assert device.save_global_variables().startswith(
        f"ERROR: Could not save to {failed_path}:"
    )
    assert blocked.read_text(encoding="utf-8") == "unchanged"
    assert device.get_global_variable("unknown").startswith(
        "ERROR: Unknown global variable"
    )


@pytest.mark.parametrize(
    "outcome", ["connected", "rejected", "timeout", "taurus unavailable"]
)
def test_archive_connection_degrades_to_disabled_writer_without_external_io(
    device, monkeypatch, outcome
):
    archive = types.SimpleNamespace(state=1, archive_it=Mock())

    def archive_proxy(name):
        assert name == "manip/general/archive"
        if outcome == "rejected":
            raise RuntimeError("archive rejected")
        return archive

    taurus = types.ModuleType("taurus")
    taurus.Device = Mock(side_effect=archive_proxy)
    monkeypatch.setitem(
        sys.modules, "taurus", None if outcome == "taurus unavailable" else taurus
    )

    class ArchiveWorker:
        def __init__(self, *, target, args):
            self.target = target
            self.args = args

        def start(self):
            assert self.daemon is True
            if outcome != "timeout":
                self.target(*self.args)

    monkeypatch.setattr(threading, "Thread", ArchiveWorker)
    device.info = Mock()
    device._init_archive_connection(timeout_seconds=0)

    if outcome == "connected":
        assert device.archive is archive
        device.write_to_archive(device.form_archive_data(1, "State", 0))
        archive.archive_it.assert_called_once()
    else:
        assert device.archive.state == 0
        assert device.archive.archive_it(None) is None
        archive.archive_it.assert_not_called()
        message = device.info.call_args.args[0]
        expected = {
            "rejected": "archive rejected",
            "timeout": "timed out",
            "taurus unavailable": "Taurus not available",
        }
        assert expected[outcome] in message
    assert taurus.Device.call_count == int(outcome in ("connected", "rejected"))


@pytest.mark.parametrize(
    ("result", "policy", "initial_state", "error"),
    [
        (0, "archive", "ON", None),
        ("local refusal", "error", "ON", "local refusal"),
        (0, "blocked", "FAULT", "check state"),
    ],
)
def test_turn_off_only_archives_an_allowed_success(
    general, device, result, policy, initial_state, error
):
    device.set_state(getattr(general.DevState, initial_state))
    device.turn_off_local = Mock(return_value=result)
    device.write_to_archive = Mock()
    device.error = Mock()

    device.turn_off()

    assert device.turn_off_local.call_count == int(policy != "blocked")
    if policy == "archive":
        payload = device.write_to_archive.call_args.args[0]
        assert payload.dataset_name == "State"
        assert payload.data.value == 0
        device.error.assert_not_called()
    else:
        device.write_to_archive.assert_not_called()
        assert error in device.error.call_args.args[0]


def test_turn_on_refuses_an_invalid_state_and_controller_poll_respects_disabled_recovery(
    general, device
):
    device.set_state(general.DevState.MOVING)
    device.turn_on_local = Mock()
    device.turn_on()

    device.turn_on_local.assert_not_called()
    assert "check state" in device._error

    device.set_state(general.DevState.FAULT)
    device.fault_recovery_enabled = 0
    device.get_controller_status_local = Mock()
    device.get_controller_status()
    device.get_controller_status_local.assert_not_called()


@pytest.mark.parametrize(
    ("value", "dtype", "expected_value"),
    [
        (1.25, "float32", 1.25),
        (128, "uintc", 128),
        (-1, "int", -1),
        (np.array([[7, 8]], dtype=np.int16), "int16", b"\x07\x00\x08\x00"),
    ],
)
def test_archive_payload_preserves_values_and_dtype(
    device, value, dtype, expected_value
):
    archive = device.form_archive_data(value, "measurement", time_stamp=12)
    assert archive.tango_device == "test/general/device"
    assert archive.data_timestamp == 12
    assert archive.dataset_name == "measurement"
    assert archive.data.value == expected_value
    assert archive.data.dtype == dtype
    if isinstance(value, np.ndarray):
        assert archive.data.shape == value.shape


def test_orders_report_pending_ready_and_compressed_payloads(general):
    class OfflineOrderDevice(general.DS_General):
        def register_order_local(self, name, value):
            if value < 0:
                return -1
            self.orders[name] = general.GeneralOrderInfo(
                order_done=False, order_timestamp=12, ready_to_delete=False
            )
            return 0

        def give_order_local(self, name):
            return self.payloads[name]

    orders = OfflineOrderDevice()
    orders.orders = {}
    name = orders.register_order(7)
    assert len(name) == 20
    assert name.isalnum() and name.upper() == name
    assert orders.register_order(-1) == "-1, could not register order"
    assert list(orders.orders) == [name]
    assert orders.is_order_ready(name) is False
    assert orders.is_order_ready("unknown") is False
    assert orders.stop_order(name) == 0
    assert orders.is_order_ready(name) is True

    samples = np.array([3, 5], dtype=np.uint8)
    orders.payloads = {name: samples, "message": "done"}
    assert (
        zlib.decompress(ast.literal_eval(orders.give_order(name))) == samples.tobytes()
    )
    assert zlib.decompress(ast.literal_eval(orders.give_order("message"))) == b"done"


def test_error_timer_and_monitor_honor_cancellation(general, device):
    device._n = 9
    device._error = "temporary"
    timer = types.SimpleNamespace(wait=Mock(side_effect=[False, False, True]))
    device.int_time(timer)
    assert (device._n, device._error) == (0, "")
    assert timer.wait.call_args_list == [call(0.5)] * 3

    stop = types.SimpleNamespace(wait=Mock(side_effect=[False, False, True]))
    device.power_dependency_poll_interval_s = 0.1
    device._observe_power_dependency = Mock(
        side_effect=[RuntimeError("read failed"), None]
    )
    device._run_power_dependency_probe_if_due = Mock()
    device.warn = Mock()
    device._power_dependency_monitor_loop(stop)
    assert stop.wait.call_args_list == [call(0.2)] * 3
    assert device._observe_power_dependency.call_count == 2
    device._run_power_dependency_probe_if_due.assert_called_once_with()
    device.warn.assert_called_once_with(
        "Power dependency monitor failed: read failed", True
    )


def test_delete_stops_maintenance_before_base_teardown(general, device, monkeypatch):
    events = Mock()
    device._stop_error_timer = events.stop_errors
    device._stop_power_dependency_monitor = events.stop_power_monitor
    monkeypatch.setattr(
        general.Device,
        "delete_device",
        lambda _device: events.base_delete(),
        raising=False,
    )

    device.delete_device()

    assert events.mock_calls == [
        call.stop_errors(),
        call.stop_power_monitor(),
        call.base_delete(),
    ]


def test_invalid_dependency_configuration_never_opens_a_proxy(
    general, device, monkeypatch
):
    proxy = Mock()
    monkeypatch.setattr(sys.modules["tango"], "DeviceProxy", proxy)
    device.power_dependency_device = "test/pdu/source"
    device.power_dependency_output_id = "malformed"
    device.power_dependency_auto_turn_on = "malformed"

    assert device._power_dependency_is_configured() is False
    assert device._power_dependency_auto_turn_on_enabled() is False
    assert device._power_dependency_allows_hardware_operation() is True
    proxy.assert_not_called()


@pytest.mark.parametrize(
    ("available", "auto_turn_on", "expected_state", "probe_pending"),
    [
        (True, 1, "STANDBY", True),
        (True, 0, "STANDBY", False),
        (False, 1, "FAULT", True),
    ],
)
def test_initialization_with_power_only_probes_and_schedules(
    general, device, monkeypatch, available, auto_turn_on, expected_state, probe_pending
):
    proxy = Mock()
    proxy.read_attribute.side_effect = lambda name: types.SimpleNamespace(
        value={"ids": [2], "states": [1]}[name]
    )
    factory = Mock(return_value=proxy)
    monkeypatch.setattr(sys.modules["tango"], "DeviceProxy", factory)
    device.power_dependency_device = "test/pdu/source"
    device.power_dependency_output_id = 2
    device.power_dependency_auto_turn_on = auto_turn_on
    device.archive_enabled = 1
    device._init_archive_connection = Mock()
    device._start_error_timer = Mock()
    device._start_power_dependency_monitor = Mock()
    device.turn_on_local = Mock()

    def find_device():
        if available:
            device._device_id_internal, device._uri = 17, b"fixture"

    device.find_device = Mock(side_effect=find_device)
    device.init_device()

    process_started = datetime.fromisoformat(device.process_started_at_utc())
    initialization_started = datetime.fromisoformat(
        device.initialization_started_at_utc()
    )
    assert process_started <= initialization_started
    device.push_change_event.assert_any_call(
        "initialization_started_at_utc", device.initialization_started_at_utc()
    )
    device._init_archive_connection.assert_called_once_with(timeout_seconds=5)
    factory.assert_called_once_with("test/pdu/source")
    assert proxy.read_attribute.call_args_list == [call("ids"), call("states")]
    device.find_device.assert_called_once_with()
    device.turn_on_local.assert_not_called()
    assert device.get_state() == getattr(general.DevState, expected_state)
    assert device._power_probe_pending is probe_pending
    if available:
        assert (
            device.hardware_connection_state()
            == general.HardwareConnectionState.CONNECTED.value
        )
        assert (
            device.initialization_state()
            == general.InitializationState.NOT_REQUESTED.value
        )
    if available and auto_turn_on:
        assert device._power_dependency_allows_hardware_operation() is False
        device.get_controller_status_local = Mock()
        device.get_controller_status()
        assert device.recover() == "Recovery skipped: hardware power is not available"
        device.get_controller_status_local.assert_not_called()


def test_power_probe_skips_transport_if_supply_disappears_or_is_not_due(
    general, device, monkeypatch
):
    device._power_probe_pending = True
    device._power_probe_due_at = 110
    clock = Mock(return_value=100)
    monkeypatch.setattr(general, "time", types.SimpleNamespace(monotonic=clock))
    device._observe_power_dependency = Mock(
        return_value=general.PowerDependencyState(True, False, "supply off")
    )
    device.probe_powered_hardware = Mock()

    device._run_power_dependency_probe_if_due()
    device._observe_power_dependency.assert_not_called()
    assert device._power_probe_pending is True

    clock.return_value = 110
    device._run_power_dependency_probe_if_due()
    device._observe_power_dependency.assert_called_once_with(force=True)
    device.probe_powered_hardware.assert_not_called()
    assert device._power_probe_pending is False


def test_auto_turn_on_failure_preserves_successful_transport_probe(general, device):
    device._power_probe_pending = True
    device._observe_power_dependency = Mock(
        return_value=general.PowerDependencyState(True, True, "available")
    )
    device.power_dependency_auto_turn_on = 1
    device.probe_powered_hardware = Mock(return_value=0)
    device.turn_on = Mock()

    device._run_power_dependency_probe_if_due()

    device.turn_on.assert_called_once_with()
    assert (
        device.hardware_connection_state()
        == general.HardwareConnectionState.CONNECTED.value
    )
    assert "did not reach ON" in device.power_dependency_status()
    assert device._error == device.power_dependency_status()


def test_power_loss_cleanup_error_is_reported_without_claiming_recovery(device):
    device.release_power_dependency_local = Mock(
        side_effect=RuntimeError("closed badly")
    )
    device.warn = Mock()
    device._release_power_dependency_transport()
    device.warn.assert_called_once_with(
        "Power-loss transport cleanup failed: closed badly", True
    )
    device.find_device = Mock()
    assert (
        device.probe_powered_hardware()
        == "hardware did not respond after power was restored"
    )
    assert device.uri() == b""
