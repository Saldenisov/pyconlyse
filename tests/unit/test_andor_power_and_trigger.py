"""Exercise the Andor server with isolated Tango and SDK doubles."""

from itertools import count
from threading import Event, Thread
from unittest.mock import Mock

import pytest
from DeviceServers.base.power_dependency import PowerDependencyState


@pytest.fixture
def andor():
    from DeviceServers.cameras.andor.DS_ANDOR_CCD import DS_ANDOR_CCD, DevState

    device = object.__new__(DS_ANDOR_CCD)
    device.camera = Mock()
    device.camera.get_trigger_mode.return_value = "ext"
    device._i2c_owner = Mock()
    device._v0_orders = Mock()
    device._configuration_error = None
    device.last_image = None
    device.trigger_mode_value = 1
    device.grabbing_thread = Mock()
    device.abort = False
    device.power_dependency_device = "test/pdu/1"
    device.power_dependency_output_id = 1
    device._power_probe_pending = False
    device._power_dependency_observed = True
    device._power_dependency_state = PowerDependencyState(True, True, "on")
    device._power_samples = count(1)
    device._last_power_sample = 0
    device._device_id_internal = 7
    device._uri = b"test"
    device._schedule_power_probe = Mock()
    device.set_state(DevState.RUNNING)
    device.set_hardware_lifecycle("READY", "SUCCEEDED", "capturing")
    return device


def test_missing_power_keeps_running_camera_and_recovers_without_reopening(andor):
    camera = andor.camera
    owner = andor._i2c_owner
    andor._read_power_dependency_state = Mock(
        side_effect=[
            PowerDependencyState(True, None, "DbImportDevice timeout"),
            PowerDependencyState(True, None, "PDU timeout"),
            PowerDependencyState(True, True, "on"),
        ]
    )
    for _ in range(2):
        assert not andor._power_dependency_allows_hardware_operation(force=True)
        assert andor.hardware_connection_state() == "POWER_STATUS_UNAVAILABLE"
        assert andor.initialization_state() == "SUCCEEDED"
        assert str(andor.get_state()) == "RUNNING"
        assert andor.camera is camera and not andor.abort
        assert andor._device_id_internal == 7 and andor._uri == b"test"
        with pytest.raises(RuntimeError, match="power is not confirmed"):
            andor.start_grabbing_local()
        with pytest.raises(RuntimeError, match="power is not confirmed"):
            andor.V0BeginOrder("{}")
        with pytest.raises(RuntimeError, match="power is not confirmed"):
            andor.TriggerSoftware()
        with pytest.raises(RuntimeError, match="power is not confirmed"):
            andor.set_trigger_mode(10)
        with pytest.raises(RuntimeError, match="power is not confirmed"):
            andor.set_exposure_time(0.1)
        with pytest.raises(RuntimeError, match="power is not confirmed"):
            andor.register_order_local("test", [1])
        with pytest.raises(RuntimeError, match="power is not confirmed"):
            andor.get_image()
    assert andor._power_dependency_allows_hardware_operation()
    assert andor.hardware_connection_state() == "READY"
    assert andor.hardware_lifecycle_status() == "capturing"
    assert andor.power_dependency_status() == "on"
    assert str(andor.get_state()) == "RUNNING"
    assert not camera.mock_calls and not owner.mock_calls
    assert not andor._v0_orders.mock_calls
    andor._schedule_power_probe.assert_not_called()


def test_confirmed_off_after_unknown_releases_camera_once(andor):
    camera, owner = andor.camera, andor._i2c_owner
    andor._apply_power_dependency_state(PowerDependencyState(True, None, "timeout"))
    for _ in range(2):
        andor._apply_power_dependency_state(PowerDependencyState(True, False, "off"))
    assert str(andor.get_state()) == "OFF"
    assert andor.hardware_connection_state() == "POWER_OFF"
    assert andor.camera is None and andor.abort
    camera.close.assert_called_once_with()
    owner.close.assert_called_once_with()
    andor._v0_orders.unavailable.assert_called_once()
    andor._apply_power_dependency_state(PowerDependencyState(True, True, "on"))
    andor._schedule_power_probe.assert_called_once()


def test_unknown_during_operator_shutdown_does_not_restart_the_camera(andor):
    from DeviceServers.cameras.andor.DS_ANDOR_CCD import DevState

    andor.power_dependency_auto_turn_on = 1
    andor._apply_power_dependency_state(PowerDependencyState(True, None, "timeout"))
    andor.camera = None
    andor.set_state(DevState.OFF)
    andor._apply_power_dependency_state(PowerDependencyState(True, True, "on"))
    andor._schedule_power_probe.assert_not_called()
    assert andor.get_state() == DevState.OFF
    assert andor.initialization_state() == "NOT_REQUESTED"
    assert andor.hardware_connection_state() == "CONNECTED"


def test_unknown_while_unpowered_still_probes_on_real_power_up(andor):
    andor._apply_power_dependency_state(PowerDependencyState(True, False, "off"))
    andor._apply_power_dependency_state(PowerDependencyState(True, None, "timeout"))
    assert str(andor.get_state()) == "OFF"
    andor._apply_power_dependency_state(PowerDependencyState(True, True, "on"))
    andor._schedule_power_probe.assert_called_once()


def test_reapplying_rejected_settings_cannot_leave_camera_ready(andor):
    andor.parameters = {"Acquisition_Controls": {"TriggerMode": 99}}
    assert "Unsupported Andor trigger" in andor.set_param_after_init_local()
    assert str(andor.get_state()) == "FAULT"
    assert "Unsupported Andor trigger" in andor.get_controller_status_local()
    andor.camera.set_trigger_mode.assert_not_called()


def test_pdu_proxy_reused_but_measurements_fresh_and_reconnect_after_error(
    andor, monkeypatch
):
    import tango

    proxy = Mock()
    proxy.read_attribute.side_effect = [
        Mock(value=[1]),
        Mock(value=[1]),
        TimeoutError("read timed out"),
        Mock(value=[1]),
        Mock(value=[0]),
    ]
    factory = Mock(return_value=proxy)
    monkeypatch.setattr(tango, "DeviceProxy", factory)
    assert andor._observe_power_dependency().powered is True
    assert andor._observe_power_dependency().powered is None
    assert factory.call_count == 1
    assert andor._observe_power_dependency().powered is False
    assert factory.call_count == 2 and proxy.read_attribute.call_count == 5


def test_late_poll_cannot_undo_newer_power_loss(andor):
    entered, finish = Event(), Event()

    def poll():
        if not entered.is_set():
            entered.set()
            assert finish.wait(3)
            return PowerDependencyState(True, True, "old on")
        return PowerDependencyState(True, False, "new off")

    andor._read_power_dependency_state = poll
    background = Thread(target=andor._observe_power_dependency)
    background.start()
    try:
        assert entered.wait(1)
        assert andor._observe_power_dependency(force=True).powered is False
    finally:
        finish.set()
        background.join(2)
    assert not background.is_alive()
    assert andor._power_dependency_state.powered is False
    andor._schedule_power_probe.assert_not_called()


@pytest.mark.parametrize("value", [99, -1, 1.5, True, None, "bad"])
def test_unsupported_trigger_does_not_change_camera_or_orders(andor, value):
    with pytest.raises(ValueError, match="Unsupported"):
        andor.set_trigger_mode(value)
    andor.camera.set_trigger_mode.assert_not_called()
    andor._v0_orders.invalidate.assert_not_called()
    assert andor.get_trigger_mode() == 1


@pytest.mark.parametrize(
    "code, mode",
    [
        (0, "int"),
        (1, "ext"),
        (6, "ext_start"),
        (7, "ext_exp"),
        (9, "ext_fvb_em"),
        (10, "software"),
        (12, "ext_charge_shift"),
    ],
)
def test_trigger_commit_is_after_sdk_confirmation(andor, code, mode):
    def write(value):
        assert andor.trigger_mode_value == 1
        andor.camera.get_trigger_mode.return_value = value
        return value

    andor.camera.set_trigger_mode.side_effect = write
    andor.write_trigger_mode(code)
    andor.camera.set_trigger_mode.assert_called_once_with(mode)
    assert andor.trigger_mode_value == andor.get_trigger_mode() == code


def test_trigger_failure_and_readback_mismatch_never_publish_request(andor):
    andor.camera.set_trigger_mode.side_effect = RuntimeError("SDK rejected")
    with pytest.raises(RuntimeError, match="SDK rejected"):
        andor.set_trigger_mode(10)
    assert andor.trigger_mode_value == andor.get_trigger_mode() == 1
    andor.camera.set_trigger_mode.side_effect = None
    with pytest.raises(RuntimeError, match="mismatch"):
        andor.set_trigger_mode(10)
    assert andor.trigger_mode_value == andor.get_trigger_mode() == 1
    andor.camera.get_trigger_mode.return_value = None
    with pytest.raises(RuntimeError, match="Unverified"):
        andor.set_trigger_mode(10)
    assert andor.trigger_mode_value is None
    with pytest.raises(RuntimeError, match="Unverified"):
        andor.get_trigger_mode()


def test_startup_rejects_bad_trigger_and_preserves_handle_for_recovery(andor):
    camera = andor.camera
    andor.camera = None
    andor._create_camera = Mock(return_value=camera)
    andor._sync_from_camera = Mock()
    andor.parameters = {"Acquisition_Controls": {"TriggerMode": 99}}
    assert "Unsupported Andor trigger" in andor.turn_on_local()
    assert "Unsupported Andor trigger" in andor.get_controller_status_local()
    assert str(andor.get_state()) == "FAULT"
    assert andor.camera is camera
    camera.close.assert_not_called()
    camera.set_trigger_mode.assert_not_called()
    assert "Unsupported Andor trigger" in andor.start_grabbing_local()
    with pytest.raises(RuntimeError, match="Unsupported Andor trigger"):
        andor.TriggerSoftware()
    with pytest.raises(RuntimeError, match="Unsupported Andor trigger"):
        andor.get_image()
    camera.snap.assert_not_called()
