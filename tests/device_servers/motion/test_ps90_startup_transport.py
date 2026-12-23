"""Passive PS90 discovery and post-settle probing on an exclusive TCP bridge."""

import pytest


@pytest.fixture
def bridge(monkeypatch):
    import owis_ps90_tcp
    from DeviceServers.motion.owis import DS_OWIS_PS90 as ps90, ps90_vendor

    events = []

    class Bridge:
        serial = "25010013"
        connected = False
        synchronized = True
        owner = None

        def __init__(self, *, ip, port, timeout, framed):
            assert framed
            self.ip = ip

        def connect(self):
            if Bridge.owner is not None:
                pytest.fail("overlapping sessions on exclusive serial bridge")
            Bridge.owner = self
            events.append(("connect", self.ip))
            self.connected = True
            return True

        def disconnect(self):
            assert Bridge.owner is self
            Bridge.owner = None
            events.append(("disconnect", self.ip))
            self.connected = False

        def get_serial_number(self):
            assert Bridge.owner is self
            events.append(("?SERNUM", self.ip))
            if self.serial is None:
                raise TimeoutError
            return self.serial

    monkeypatch.setattr(owis_ps90_tcp, "OwisPS90TCP", Bridge)
    monkeypatch.setattr(ps90_vendor, "sleep", lambda _: None)
    device = ps90.DS_OWIS_PS90()
    device._device_id_internal, device._uri = -1, b""
    device.set_state(ps90.DevState.OFF)
    device.serial_number = 25010013
    device.controller_ip = "192.0.2.1"
    device._read_power_dependency_state = lambda: (True, "test supply")
    device.info = device.error = lambda *_: None
    device.init_axis_local = lambda *_: pytest.fail("passive probe initialised an axis")
    device.find_device()
    assert events == [("connect", device.controller_ip)]
    return device, events, ps90.DevState


def test_settled_startup_rechecks_identity_without_reopening_bridge(bridge):
    device, events, states = bridge
    session = device.lib
    assert device.probe_powered_hardware() == 0
    assert device.lib is session
    assert events == [("connect", device.controller_ip), ("?SERNUM", device.controller_ip)]
    assert device.get_state() == states.STANDBY
    assert device.initialization_state() == "NOT_REQUESTED"


def test_explicit_rediscovery_replaces_the_session_without_axis_queries(bridge):
    device, events, _ = bridge
    old = device.lib
    device._read_power_dependency_state = lambda: (None, "no configured supply")
    device.find_device()
    assert device.lib is not old and not old._controller.connected
    assert [action for action, _ in events] == ["connect", "disconnect", "connect"]


def test_denied_rediscovery_preserves_live_transport_and_id(bridge):
    device, events, states = bridge
    session = device.lib
    active = device.follow = {1: object()}
    device.set_state(states.MOVING)
    device.find_device()
    assert device.probe_powered_hardware() != 0
    assert device.follow is active
    assert device.get_state() == states.MOVING
    assert device.lib is session
    assert (device._device_id_internal, device._uri) == (device.control_unit_id, b"25010013")
    assert events == [("connect", device.controller_ip)]


def test_unknown_supply_during_settled_probe_never_authorizes_reuse(bridge):
    device, events, states = bridge
    device._read_power_dependency_state = lambda: (None, "PDU unavailable")
    assert device.probe_powered_hardware() != 0
    assert device._device_id_internal == -1
    assert device.get_state() == states.FAULT
    assert events == [("connect", device.controller_ip)]


@pytest.mark.parametrize("configured", [None, -1, True, "invalid"])
def test_invalid_configured_identity_cannot_authorize_power_probe(bridge, configured):
    device, events, states = bridge
    device.serial_number = configured
    assert device.probe_powered_hardware() != 0
    assert device.get_state() == states.FAULT
    assert [action for action, _ in events] == ["connect", "disconnect"]


def test_numeric_zero_is_a_valid_configured_identity(bridge):
    device, events, _ = bridge
    device.serial_number = 0
    type(device.lib._controller).serial = "0"
    assert device.probe_powered_hardware() == 0
    assert device._uri == b"0"
    assert [action for action, _ in events] == ["connect", "disconnect", "connect", "?SERNUM"]


@pytest.mark.parametrize("reply", ["9999", "", "invalid", None])
def test_failed_serial_probe_retires_session_without_inline_retry(bridge, reply):
    device, events, states = bridge
    device.lib._controller.serial = reply
    assert device.probe_powered_hardware() != 0
    assert device.get_state() == states.FAULT
    assert (device._device_id_internal, device._uri) == (-1, b"")
    assert [action for action, _ in events] == ["connect", "?SERNUM", "disconnect"]
    assert device.probe_powered_hardware() == 0
    assert [action for action, _ in events[3:]] == ["connect", "?SERNUM"]


@pytest.mark.parametrize("change", ["endpoint", "profile", "fault", "framing", "power", "unknown"])
def test_restored_or_changed_controller_gets_new_verified_session(bridge, change):
    device, events, states = bridge
    old = device.lib
    if change == "endpoint":
        device.controller_ip = "192.0.2.2"
    elif change == "profile":
        device.ovis_tcp_hold_current_percent = 29
    elif change == "fault":
        device.set_state(states.FAULT)
    elif change == "framing":
        old._controller.synchronized = False
    elif change == "power":
        device._handle_power_dependency_off("test supply")
        assert not old._controller.connected
        device.set_state(states.INIT)
    else:
        device._handle_power_dependency_unavailable("unknown supply")
        assert old._controller.connected
        device.set_state(states.INIT)
    assert device.probe_powered_hardware() == 0
    assert device.lib is not old and not old._controller.connected
    assert events == [
        ("connect", "192.0.2.1"), ("disconnect", "192.0.2.1"),
        ("connect", device.controller_ip), ("?SERNUM", device.controller_ip),
    ]
    assert device.lib._ovihold == device.ovis_tcp_hold_current_percent
