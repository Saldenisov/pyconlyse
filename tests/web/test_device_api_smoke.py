import importlib
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

from flask import Flask
import numpy as np
import pytest


def _install_tango_stub():
    if "tango" in sys.modules:
        return

    tango = types.ModuleType("tango")

    class AttrWriteType:
        READ = 0
        READ_WRITE = 1

    tango.AttrWriteType = AttrWriteType
    tango.Database = lambda: None
    tango.DeviceProxy = lambda _name: None
    sys.modules["tango"] = tango


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "web" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

_install_tango_stub()


class FakeAttribute:
    def __init__(self, value):
        self.value = value
        self.quality = "ATTR_VALID"
        self.time = SimpleNamespace(tv_sec=1710000000)


class FakeAttributeConfig:
    def __init__(self, writable=1, data_type="float", unit="", description=""):
        self.writable = writable
        self.data_type = data_type
        self.unit = unit
        self.description = description


class FakeCommandConfig:
    def __init__(self):
        self.in_type = "DevVar"
        self.out_type = "DevVar"
        self.in_type_desc = "input"
        self.out_type_desc = "output"


class FakeDevice:
    def __init__(self, name, state="ON", status="OK", attributes=None, attr_configs=None):
        self.name = name
        self._state = state
        self._status = status
        self.attributes = dict(attributes or {})
        self.attr_configs = dict(attr_configs or {})
        self.command_calls = []
        self.source = None

    def set_source(self, source):
        self.source = source

    def state(self):
        return self._state

    def status(self):
        return self._status

    def info(self):
        return SimpleNamespace(dev_class="FakeDS", server_id="fake/server")

    def get_attribute_list(self):
        return list(self.attributes.keys())

    def read_attribute(self, attr_name):
        if attr_name not in self.attributes:
            raise KeyError(attr_name)
        return FakeAttribute(self.attributes[attr_name])

    def write_attribute(self, attr_name, value):
        self.attributes[attr_name] = value

    def get_attribute_config(self, attr_name):
        return self.attr_configs.get(attr_name, FakeAttributeConfig())

    def get_command_list(self):
        return [
            "set_channels_states",
            "move_axis_abs",
            "move_axis",
            "stop_axis",
            "stop_movement",
            "set_output_state",
            "set_current",
            "turn_on",
        ]

    def get_command_config(self, _command_name):
        return FakeCommandConfig()

    def command_inout(self, command_name, args=None):
        self.command_calls.append((command_name, args))

        if command_name == "set_channels_states":
            self.attributes["output_statuses"] = args
            return 0

        if command_name == "move_axis_abs":
            target = args[0] if isinstance(args, list) else args
            self.attributes["position"] = float(target)
            return 0

        if command_name in {"move_axis", "define_position_axis"}:
            if isinstance(args, list) and len(args) >= 2:
                axis = int(args[0])
                value = float(args[1])
                positions = self.attributes.get("positions_map", {1: 0.0, 2: 0.0})
                positions[axis] = value
                self.attributes["positions_map"] = positions
                self.attributes["positions"] = str(positions)
            return 0

        if command_name in {"stop_axis", "stop_movement"}:
            return 0

        if command_name == "turn_on":
            self._state = "ON"
            return 0

        if command_name == "set_output_state":
            slot_id = int(args[0])
            value = int(args[1])
            self._set_slot_state(slot_id, value)
            return 0

        if command_name == "set_current":
            slot_id = int(float(args[0]))
            value = float(args[1])
            self._set_slot_current(slot_id, value)
            return 0

        return 0

    def _set_slot_state(self, slot_id, value):
        ids = list(self.attributes.get("ids", []))
        if slot_id in ids:
            idx = ids.index(slot_id)
            states = list(self.attributes.get("states", []))
            if idx < len(states):
                states[idx] = value
                self.attributes["states"] = states

    def _set_slot_current(self, slot_id, value):
        ids = list(self.attributes.get("ids", []))
        if slot_id in ids:
            idx = ids.index(slot_id)
            currents = list(self.attributes.get("currents_setpoint", []))
            if idx < len(currents):
                currents[idx] = value
                self.attributes["currents_setpoint"] = currents


class FakeDatabase:
    def __init__(self, devices, properties):
        self.devices = devices
        self.properties = properties

    def get_device_exported(self, _pattern):
        return list(self.devices.keys())

    def get_device_property_list(self, device_name, _pattern):
        return list(self.properties.get(device_name, {}).keys())

    def get_device_property(self, device_name, prop_name):
        device_props = self.properties.get(device_name, {})
        return {prop_name: device_props.get(prop_name, [])}

    def get_device_info(self, device_name):
        device = self.devices[device_name]
        return SimpleNamespace(
            class_name=getattr(device.info(), "dev_class", "FakeDS"),
            ds_full_name=getattr(device.info(), "server_id", "fake/server"),
            server=getattr(device.info(), "server_id", "fake/server"),
        )


class FakeStarter(FakeDevice):
    def __init__(self):
        super().__init__("tango/admin/fake")

    def command_inout(self, command_name, args=None):
        if command_name == "DevGetRunningServers":
            return ["fake/server"]
        if command_name == "DevGetStopServers":
            return []
        if command_name == "DevReadLog":
            if args == "fake/server":
                return "INFO server started\nERROR simulated transport fault"
            if args == "Starter":
                return "fake/server started"
        return super().command_inout(command_name, args)


def _build_fake_backend():
    devices = {
        "pdu/netio/1": FakeDevice(
            "pdu/netio/1",
            attributes={
                "ids": [1, 2, 3, 4],
                "names": ["Output 1", "Output 2", "Output 3", "Output 4"],
                "output_statuses": [1, 0, 1, 0],
                "name": "NETIO PDU",
            },
        ),
        "manip/v0/dv04": FakeDevice(
            "manip/v0/dv04",
            attributes={"position": 1.25},
            attr_configs={"position": FakeAttributeConfig(unit="mm")},
        ),
        "elyse/motorized/owis": FakeDevice(
            "elyse/motorized/owis",
            attributes={
                "positions": "{1: 0.0, 2: 1.0}",
                "states": "{1: 1, 2: 3}",
                "positions_map": {1: 0.0, 2: 1.0},
            },
        ),
        "power/itest/1": FakeDevice(
            "power/itest/1",
            attributes={
                "ids": [11, 12],
                "names": ["Slot 11", "Slot 12"],
                "states": [1, 0],
                "currents_setpoint": [0.5, 1.0],
                "currents_meas": [0.45, 0.95],
                "current_limits": [-1.0, 2.0, -1.0, 2.0],
                "voltages_meas": [5.0, 5.1],
            },
        ),
    }

    properties = {
        "manip/v0/dv04": {
            "unit": ["mm"],
            "limit_min": ["-10"],
            "limit_max": ["10"],
            "friendly_name": ["dv04"],
            "preset_pos": ["0", "5"],
        },
        "power/itest/1": {
            "tab_config": [
                json.dumps(
                    {
                        "VD": {"slots": [11], "defaults": {"11": 0.4}, "enabled": True},
                        "VD2": {"slots": [12], "defaults": {"12": 0.8}, "enabled": True},
                        "RF": {"slots": [], "defaults": {}, "enabled": True},
                        "ALL": {"slots": [11, 12], "defaults": {}, "enabled": True},
                    }
                )
            ]
        },
    }

    return devices, properties


def _make_client(monkeypatch):
    monkeypatch.setenv("TANGO_HOST", "stub.invalid:1")
    monkeypatch.setenv("PYCONLYSE_TANGO_HOST", "stub.invalid:1")
    sys.modules.pop("device_api", None)
    device_api_module = importlib.import_module("device_api")
    device_api_module.device_cache.clear()
    if not hasattr(device_api_module.tango, 'DevSource'):
        monkeypatch.setattr(device_api_module.tango, 'DevSource', SimpleNamespace(DEV='DEV'), raising=False)

    devices, properties = _build_fake_backend()
    fake_db = FakeDatabase(devices, properties)

    def fake_proxy(device_name):
        name = str(device_name)
        prefix = "tango://stub.invalid:1/"
        if name.startswith(prefix):
            name = name[len(prefix):]
        return devices[name]

    monkeypatch.setattr(
        device_api_module.tango_gateway,
        "create_device_proxy",
        fake_proxy,
        raising=False,
    )
    monkeypatch.setattr(
        device_api_module.tango_gateway,
        "create_database",
        lambda: fake_db,
        raising=False,
    )

    app = Flask(__name__)
    app.register_blueprint(device_api_module.device_api)
    return app.test_client(), devices


def test_device_listing_and_standa_properties_smoke(monkeypatch):
    client, _devices = _make_client(monkeypatch)

    devices_response = client.get("/api/devices")
    devices_payload = devices_response.get_json()

    assert devices_response.status_code == 200
    assert devices_payload["success"] is True
    assert len(devices_payload["devices"]) == 4

    props_response = client.get("/api/device/manip/v0/dv04/properties")
    props_payload = props_response.get_json()

    assert props_response.status_code == 200
    assert props_payload["success"] is True
    assert props_payload["unit"] == ["mm"]
    assert props_payload["limit_min"] == ["-10"]


def test_snapshot_monitor_public_facade_delegates_without_starting_on_import(monkeypatch):
    _client, _devices = _make_client(monkeypatch)
    device_api_module = importlib.import_module("device_api")
    calls = []
    monkeypatch.setattr(
        device_api_module._device_snapshot_service,
        "start_monitor",
        lambda interval: calls.append(interval) or True,
    )

    assert device_api_module.start_device_snapshot_monitor(7.5) is True
    assert calls == [7.5]


def test_dashboard_state_probe_retries_delayed_tango_connection(monkeypatch):
    client, devices = _make_client(monkeypatch)
    device_api_module = importlib.import_module("device_api")
    device = devices["manip/v0/dv04"]
    original_state = device.state
    attempts = {"count": 0}

    def delayed_once():
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("The connection request was delayed")
        return original_state()

    device.state = delayed_once
    monkeypatch.setattr(device_api_module.time, "sleep", lambda _seconds: None)

    response = client.get(
        "/api/devices?probe_state=1&include_dserver=1&include_admin=1&refresh=1"
    )
    payload = response.get_json()
    selected = next(item for item in payload["devices"] if item["name"] == "manip/v0/dv04")

    assert response.status_code == 200
    assert selected["available"] is True
    assert selected["state"] == "ON"
    assert attempts["count"] == 2


def test_generic_device_lazy_endpoints_smoke(monkeypatch):
    client, _devices = _make_client(monkeypatch)

    summary_response = client.get("/api/device/manip/v0/dv04/summary")
    summary_payload = summary_response.get_json()
    assert summary_response.status_code == 200
    assert summary_payload["success"] is True
    assert summary_payload["device_info"]["name"] == "manip/v0/dv04"
    assert summary_payload["device_info"]["state"] == "ON"

    info_response = client.get(
        "/api/device/manip/v0/dv04/info?include_properties=0&include_attributes=0&include_commands=0"
    )
    info_payload = info_response.get_json()
    assert info_response.status_code == 200
    assert info_payload["success"] is True
    assert "properties" not in info_payload["device_info"]
    assert "attributes" not in info_payload["device_info"]
    assert "commands" not in info_payload["device_info"]

    attrs_response = client.get("/api/device/manip/v0/dv04/attributes")
    attrs_payload = attrs_response.get_json()
    assert attrs_response.status_code == 200
    assert attrs_payload["success"] is True
    assert attrs_payload["attributes"]["position"]["writable"] is True
    assert attrs_payload["attributes"]["position"]["unit"] == "mm"

    commands_response = client.get("/api/device/manip/v0/dv04/commands")
    commands_payload = commands_response.get_json()
    assert commands_response.status_code == 200
    assert commands_payload["success"] is True
    assert "move_axis_abs" in commands_payload["commands"]


def test_server_diagnostics_returns_state_error_details_and_logs(monkeypatch):
    client, devices = _make_client(monkeypatch)
    device_api_module = importlib.import_module("device_api")
    devices["manip/v0/dv04"].attributes.update(
        {
            "last_error": "USB reconnect scheduled",
            "fault_recovery_status": "attempt=2",
            "hardware_connection_state": "POWER_OFF",
            "initialization_state": "NOT_REQUESTED",
            "hardware_lifecycle_status": "power PDU output 2 is OFF",
        }
    )
    starter = FakeStarter()
    monkeypatch.setattr(
        device_api_module,
        "_find_starter_for_server",
        lambda _server, **_kwargs: ("tango/admin/fake", starter, {"fake/server"}, set()),
    )

    response = client.get(
        "/api/server/fake/server/diagnostics?device_name=manip/v0/dv04"
    )
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["running"] is True
    assert payload["device"]["state"] == "ON"
    assert (
        payload["device"]["error_attributes"]["last_error"]
        == "USB reconnect scheduled"
    )
    assert payload["device"]["error_attributes"]["hardware_connection_state"] == "POWER_OFF"
    assert payload["device"]["error_attributes"]["initialization_state"] == "NOT_REQUESTED"
    assert payload["server_log"]["available"] is True
    assert "simulated transport fault" in payload["server_log"]["text"]


def test_server_diagnostics_keeps_device_status_when_starter_is_unreachable(monkeypatch):
    client, _devices = _make_client(monkeypatch)
    device_api_module = importlib.import_module("device_api")
    monkeypatch.setattr(
        device_api_module,
        "_find_starter_for_server",
        lambda _server, **_kwargs: (_ for _ in ()).throw(RuntimeError("Starter offline")),
    )

    response = client.get(
        "/api/server/fake/server/diagnostics?device_name=manip/v0/dv04"
    )
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["starter_error"] == "Starter offline"
    assert payload["device"]["state"] == "ON"
    assert payload["server_log"]["available"] is False


def test_server_diagnostics_retries_delayed_device_connection(monkeypatch):
    client, devices = _make_client(monkeypatch)
    device_api_module = importlib.import_module("device_api")
    device = devices["manip/v0/dv04"]
    original_state = device.state
    attempts = {"count": 0}

    def delayed_once():
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("The connection request was delayed")
        return original_state()

    device.state = delayed_once
    monkeypatch.setattr(device_api_module.time, "sleep", lambda _seconds: None)

    response = client.get(
        "/api/server/fake/server/diagnostics?device_name=manip/v0/dv04"
    )
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["device"]["available"] is True
    assert payload["device"]["state"] == "ON"
    assert attempts["count"] == 2


def test_netio_page_routes_smoke(monkeypatch):
    client, devices = _make_client(monkeypatch)

    pdu_response = client.get("/api/device/pdu/netio/1/pdu/outputs")
    pdu_payload = pdu_response.get_json()
    assert pdu_response.status_code == 200
    assert pdu_payload["success"] is True
    assert pdu_payload["outputs"][0]["id"] == 1
    assert pdu_payload["outputs"][0]["state"] == 1

    attrs_response = client.get("/api/device/pdu/netio/1/attributes")
    attrs_payload = attrs_response.get_json()

    assert attrs_response.status_code == 200
    assert attrs_payload["success"] is True
    assert attrs_payload["attributes"]["output_statuses"]["value"] == [1, 0, 1, 0]

    cmd_response = client.post(
        "/api/device/pdu/netio/1/command/set_channels_states",
        json={"args": [1, 1, 0, 0]},
    )
    cmd_payload = cmd_response.get_json()

    assert cmd_response.status_code == 200
    assert cmd_payload["success"] is True
    assert cmd_payload["verified_states"][:4] == [1, 1, 0, 0]
    assert devices["pdu/netio/1"].command_calls[-1][0] == "set_channels_states"


def test_netio_command_returns_409_on_readback_mismatch(monkeypatch):
    client, devices = _make_client(monkeypatch)
    netio = devices["pdu/netio/1"]

    def _no_apply(command_name, args=None):
        netio.command_calls.append((command_name, args))
        return 0

    netio.command_inout = _no_apply

    cmd_response = client.post(
        "/api/device/pdu/netio/1/command/set_channels_states",
        json={"args": [0, 0, 0, 0]},
    )
    cmd_payload = cmd_response.get_json()

    assert cmd_response.status_code == 409
    assert cmd_payload["success"] is False
    assert "readback states" in cmd_payload["error"]
    assert cmd_payload["requested_states"] == [0, 0, 0, 0]


def test_netio_output_fallback_does_not_hide_non_attribute_read_errors(monkeypatch):
    client, devices = _make_client(monkeypatch)
    netio = devices["pdu/netio/1"]
    original_read = netio.read_attribute
    reads = []

    def fail_states_only(attr_name):
        reads.append(attr_name)
        if attr_name == "states":
            raise RuntimeError("transport disconnected")
        return original_read(attr_name)

    netio.read_attribute = fail_states_only

    response = client.get("/api/device/pdu/netio/1/pdu/outputs")
    payload = response.get_json()

    assert response.status_code == 500
    assert payload["error"] == "transport disconnected"
    assert "output_statuses" not in reads


def test_standa_page_routes_smoke(monkeypatch):
    client, _devices = _make_client(monkeypatch)

    attr_response = client.get("/api/device/manip/v0/dv04/attribute/position")
    attr_payload = attr_response.get_json()
    assert attr_response.status_code == 200
    assert attr_payload["value"] == 1.25

    move_response = client.post(
        "/api/device/manip/v0/dv04/command/move_axis_abs",
        json={"args": [3.5]},
    )
    move_payload = move_response.get_json()
    assert move_response.status_code == 200
    assert move_payload["success"] is True

    verify_response = client.get("/api/device/manip/v0/dv04/attribute/position")
    verify_payload = verify_response.get_json()
    assert verify_payload["value"] == 3.5

    state_response = client.get("/api/device/manip/v0/dv04/state")
    state_payload = state_response.get_json()
    assert state_response.status_code == 200
    assert state_payload["state"] == "ON"


def test_single_attribute_route_serializes_numpy_spectra(monkeypatch):
    client, devices = _make_client(monkeypatch)
    devices["pdu/netio/1"].attributes["ids"] = np.array([1, 2, 3, 4], dtype=np.int32)

    response = client.get("/api/device/pdu/netio/1/attribute/ids")

    assert response.status_code == 200
    assert response.get_json()["value"] == [1, 2, 3, 4]


def test_owis_page_routes_smoke(monkeypatch):
    client, devices = _make_client(monkeypatch)

    attrs_response = client.get("/api/device/elyse/motorized/owis/attributes")
    attrs_payload = attrs_response.get_json()
    assert attrs_response.status_code == 200
    assert attrs_payload["success"] is True
    assert "positions" in attrs_payload["attributes"]

    move_response = client.post(
        "/api/device/elyse/motorized/owis/command/move_axis",
        json={"args": [1, 4.2]},
    )
    assert move_response.status_code == 200

    define_response = client.post(
        "/api/device/elyse/motorized/owis/command/define_position_axis",
        json={"args": [2, 6.5]},
    )
    assert define_response.status_code == 200
    assert devices["elyse/motorized/owis"].attributes["positions_map"][2] == 6.5

    stop_response = client.post(
        "/api/device/elyse/motorized/owis/command/stop_axis",
        json={"args": [1]},
    )
    stop_payload = stop_response.get_json()
    assert stop_response.status_code == 200
    assert stop_payload["success"] is True


def test_itest_page_routes_smoke(monkeypatch):
    client, _devices = _make_client(monkeypatch)

    ds_slots_response = client.get("/api/device/ds_itest_psu/power/itest/1/slots")
    ds_slots_payload = ds_slots_response.get_json()
    assert ds_slots_response.status_code == 200, ds_slots_payload
    assert ds_slots_payload["success"] is True
    assert ds_slots_payload["slot_count"] == 2
    assert ds_slots_payload["slots"][0]["id"] == 11

    tab_config_response = client.get("/api/device/ds_itest_psu/power/itest/1/tab_config")
    tab_config_payload = tab_config_response.get_json()
    assert tab_config_response.status_code == 200
    assert tab_config_payload["success"] is True
    assert tab_config_payload["tab_configs"]["V0"]["slots"] == [11]
    assert tab_config_payload["tab_configs"]["REF"]["slots"] == []

    all_slots_response = client.get("/api/device/itest/power/itest/1/all_slots")
    all_slots_payload = all_slots_response.get_json()
    assert all_slots_response.status_code == 200
    assert all_slots_payload["success"] is True
    assert all_slots_payload["ids"] == [11, 12]

    output_response = client.post(
        "/api/device/itest/power/itest/1/slot/11/output",
        json={"state": 0},
    )
    output_payload = output_response.get_json()
    assert output_response.status_code == 200
    assert output_payload["success"] is True

    current_post_response = client.post(
        "/api/device/itest/power/itest/1/slot/11/current",
        json={"value": 1.2},
    )
    current_post_payload = current_post_response.get_json()
    assert current_post_response.status_code == 200
    assert current_post_payload["success"] is True

    current_get_response = client.get("/api/device/itest/power/itest/1/slot/11/current")
    current_get_payload = current_get_response.get_json()
    assert current_get_response.status_code == 200
    assert current_get_payload["success"] is True
    assert current_get_payload["slot_id"] == 11
    assert current_get_payload["current_setpoint"] == 1.2


def test_itest_restore_confirms_setpoint_from_live_server(monkeypatch):
    import tango

    client, devices = _make_client(monkeypatch)
    device = devices['power/itest/1']
    stale = device.read_attribute('currents_setpoint')
    read = device.read_attribute

    def read_attribute(name):
        if name == 'currents_setpoint' and device.source != tango.DevSource.DEV:
            return stale
        return read(name)

    monkeypatch.setattr(device, 'read_attribute', read_attribute)
    response = client.post('/api/device/ds_itest_psu/power/itest/1/slot/11/current', json={'current': 1.5})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()['current_setpoint'] == 1.5

    monkeypatch.setattr(device, '_set_slot_current', lambda *_args: None)
    response = client.post('/api/device/ds_itest_psu/power/itest/1/slot/11/current', json={'current': 1.55})
    assert response.status_code == 409
    assert response.get_json()['current_setpoint'] == 1.5


def test_laser_pointing_mapping_parser_accepts_exported_ordered_dict_repr():
    device_api_module = importlib.import_module("device_api")

    parsed = device_api_module._parse_controller_mapping(
        "OrderedDict([('point1', {'CrimpingDiaphragm1': 40}), "
        "('point3', {'CrimpingDiaphragm1': 10})])"
    )

    assert list(parsed) == ["point1", "point3"]
    assert parsed["point3"]["CrimpingDiaphragm1"] == 10


def test_laser_pointing_flipper_is_owned_by_matching_camera():
    device_api_module = importlib.import_module("device_api")

    assert device_api_module._is_owned_laser_flipper(
        "Shutter1", "manip/V0/Cam1_V0"
    )
    assert device_api_module._is_owned_laser_flipper(
        "Shutter2", "manip/V0/Cam1_V0"
    )
    assert device_api_module._is_owned_laser_flipper(
        "Shutter2", "manip/V0/Cam2_V0"
    )
    assert device_api_module._is_owned_laser_flipper(
        "Shutter1", "manip/V0/Cam2_V0"
    )


def test_tango_retry_handles_serialization_monitor_timeout(monkeypatch):
    device_api_module = importlib.import_module("device_api")
    calls = []
    sleeps = []

    def transient_read():
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError(
                "API_CommandTimedOut: Not able to acquire serialization monitor"
            )
        return "ready"

    monkeypatch.setattr(device_api_module.time, "sleep", sleeps.append)

    assert device_api_module._with_tango_retry(
        transient_read, attempts=2, delay=0.25
    ) == "ready"
    assert len(calls) == 2
    assert sleeps == [0.25]


@pytest.mark.parametrize("camera_number, source_capability, expected", [
    (1, None, False), (1, True, True), (2, True, False),
])
def test_laser_pointing_snapshot_exposes_convergence_and_interlock(monkeypatch, camera_number, source_capability, expected):
    client, devices = _make_client(monkeypatch)
    controller_name = "manip/v0/laserpointing-cam1"
    camera_name = f"manip/v0/cam{camera_number}"
    x_name = "manip/v0/x1"
    y_name = "manip/v0/y1"
    stage_name = "manip/general/owis-aggregator"
    diaphragm_name = "manip/v0/dv01"
    half_wave_name = "manip/v0/l-2_1"
    flipper_name = "manip/v0/s1"
    controller = FakeDevice(
        controller_name,
        attributes={
            "get_rules": str({"point1": {"CrimpingDiaphragm1": 40}}),
            "get_ds_dict": str({
                "Camera": camera_name,
                "ActuatorX1": x_name,
                "ActuatorY1": y_name,
                "CrimpingDiaphragm1": diaphragm_name,
                "HalfWavePlate1": half_wave_name,
                "Shutter1": flipper_name,
                "TranslationStage1": (stage_name, [3]),
            }),
            "get_groups": str({
                "Actuators 1": ("ActuatorX1", "ActuatorY1"),
                "Translation stages": "TranslationStage1",
            }),
            "automatic_search_status": "running",
            "automatic_preparation_version": 1,
            "automatic_search_progress": json.dumps({
                "phase": "measuring",
                "roundness_error_pct": 3.2,
                "reference_roundness_pct": 96.0,
                "test_roundness_pct": 93.0,
            }),
            "automatic_search_config": json.dumps({
                "tolerance_px": 2,
                "roundness_tolerance_pct": 7,
            }),
            "automatic_search_history": json.dumps([
                {
                    "elapsed_s": 4.5,
                    "roundness_error_pct": 3.2,
                    "error_px": 3.2,
                    "actuator_group": 1,
                    "diaphragm": 1,
                }
            ]),
            "adaptive_search_model_json": json.dumps({
                "group1": {"point3": {"safe_step": 2.5}},
            }),
            "alignment_reference_json": json.dumps({
                "revision": 2,
                "accepted_at_utc": "2026-09-18T08:00:00+00:00",
            }),
            "alignment_reference_revision": 2,
            "alignment_pending_reference_json": json.dumps({
                "session_id": "pending-session",
            }),
            "alignment_session_event_json": json.dumps({
                "event_type": "search_completed",
            }),
            "alignment_session_event_count": 12,
            "active_point": "point3",
            "active_actuator_group": 1,
            "actuator_initialization_status": json.dumps({
                "phase": "ready_to_initialize",
                "group": 1,
            }),
        },
    )
    if source_capability is not None:
        controller.attributes["source_staged_alignment_supported"] = source_capability
    controller.get_command_list = lambda: [
        "start_automatic_search",
        "pause_automatic_search",
        "resume_automatic_search",
        "cancel_automatic_search",
        "accept_alignment_reference",
        "save_current_alignment_reference",
        "apply_controller_point",
        "select_manual_point",
        "initialize_active_pair",
        "move_active_actuator",
    ]
    devices[controller_name] = controller
    devices[camera_name] = FakeDevice(
        camera_name, attributes={
            "cg": "{'X': 12, 'Y': 18}",
            "cg_valid": True,
            "isgrabbing": True,
            "beam_visibility_status": "beam_visible",
            "beam_visibility_message": "A distinct laser beam is visible.",
            "ambient_light_high": False,
            "beam_background": 12.5,
            "beam_contrast": 180.0,
            "beam_foreground_fraction": 0.24,
        }
    )
    devices[x_name] = FakeDevice(x_name, attributes={
        "position": 1.5,
        "hardware_connection_state": "READY",
        "initialization_state": "SUCCEEDED",
        "hardware_lifecycle_status": "axis ready",
    })
    devices[y_name] = FakeDevice(y_name, attributes={
        "position": -2.0,
        "hardware_connection_state": "DISCONNECTED",
        "initialization_state": "NOT_REQUESTED",
        "hardware_lifecycle_status": "USB unavailable",
    })
    devices[x_name]._state = "ON"
    devices[y_name]._state = "STANDBY"
    devices[stage_name] = FakeDevice(stage_name, attributes={
        "pos3": -700.0,
        "hardware_connection_state": "READY",
        "initialization_state": "SUCCEEDED",
        "hardware_lifecycle_status": "OWIS ready",
    })
    devices[diaphragm_name] = FakeDevice(
        diaphragm_name,
        attributes={
            "position": 40.0,
            "hardware_connection_state": "READY",
            "initialization_state": "SUCCEEDED",
            "hardware_lifecycle_status": "diaphragm ready",
        },
        attr_configs={"position": FakeAttributeConfig(unit="%")},
    )
    devices[half_wave_name] = FakeDevice(
        half_wave_name,
        attributes={
            "position": 100.0,
            "hardware_connection_state": "READY",
            "initialization_state": "SUCCEEDED",
            "hardware_lifecycle_status": "wave plate ready",
        },
        attr_configs={"position": FakeAttributeConfig(unit="%")},
    )
    devices[flipper_name] = FakeDevice(
        flipper_name,
        attributes={
            "position": 0.0,
            "commanded_flipper_state": "UP_BLOCKED",
        },
        attr_configs={"position": FakeAttributeConfig(unit="state")},
    )
    fake_db = importlib.import_module("device_api").tango_gateway.create_database()
    fake_db.properties[diaphragm_name] = {
        "friendly_name": ["IrisExp_1"],
        "preset_pos": ["0", "5", "10", "15", "25", "40", "100"],
        "unit": ["%"],
        "limit_min": ["0"],
        "limit_max": ["100"],
    }
    fake_db.properties[half_wave_name] = {
        "friendly_name": ["Lambda_2_Exp"],
        "preset_pos": ["0", "5", "10", "15", "20", "50", "100"],
        "unit": ["%"],
        "limit_min": ["0"],
        "limit_max": ["100"],
    }

    response = client.get(f"/api/laser-pointing/{controller_name}/snapshot")
    payload = response.get_json()

    assert response.status_code == 200
    snapshot = payload["snapshot"]
    assert snapshot["capabilities"]["interlocked_motion"] is True
    assert snapshot["capabilities"]["manual_point_selection"] is True
    assert snapshot["capabilities"]["initialize_active_pair"] is True
    assert snapshot["capabilities"]["automatic_preparation"] is True
    assert snapshot["capabilities"]["source_staged_alignment"] is expected
    assert snapshot["capabilities"]["pause_search"] is True
    assert snapshot["capabilities"]["resume_search"] is True
    assert snapshot["capabilities"]["cancel_search_keep_current"] is True
    assert snapshot["capabilities"]["accept_alignment_reference"] is True
    assert snapshot["capabilities"]["save_current_alignment_reference"] is True
    assert snapshot["active_point"] == "point3"
    assert snapshot["active_actuator_group"] == 1
    assert snapshot["automatic_search"]["history"][0]["elapsed_s"] == 4.5
    assert (
        snapshot["automatic_search"]["history"][0]["roundness_error_pct"]
        == 3.2
    )
    assert snapshot["automatic_search"]["config"]["roundness_tolerance_pct"] == 7
    assert (
        snapshot["automatic_search"]["adaptive_model"]["group1"]["point3"][
            "safe_step"
        ]
        == 2.5
    )
    assert snapshot["automatic_search"]["reference_revision"] == 2
    assert snapshot["automatic_search"]["pending_reference"]["session_id"] == "pending-session"
    assert snapshot["automatic_search"]["session_event_count"] == 12
    assert snapshot["pair_initialization"]["group"] == 1
    assert snapshot["camera"]["grabbing"] is True
    assert snapshot["camera"]["beam_visibility_status"] == "beam_visible"
    assert snapshot["camera"]["ambient_light_high"] is False
    assert snapshot["camera"]["beam_background"] == 12.5
    assert snapshot["camera"]["beam_contrast"] == 180.0
    assert snapshot["camera"]["beam_foreground_fraction"] == 0.24
    assert snapshot["actuators"][0]["ready"] is True
    assert snapshot["actuators"][0]["move_supported"] is True
    assert snapshot["actuators"][1]["disconnected"] is True
    assert snapshot["diaphragms"] == [{
        "role": "CrimpingDiaphragm1",
        "control_type": "diaphragm",
        "friendly_name": "IrisExp_1",
        "device": diaphragm_name,
        "position": 40.0,
        "preset_positions": [0.0, 5.0, 10.0, 15.0, 25.0, 40.0, 100.0],
        "unit": "%",
        "minimum": 0.0,
        "maximum": 100.0,
        "state": "ON",
        "move_supported": True,
        "stop_supported": True,
        "hardware_connection_state": "READY",
        "initialization_state": "SUCCEEDED",
        "hardware_lifecycle_status": "diaphragm ready",
        "disconnected": False,
        "ready": True,
    }]
    assert snapshot["other_devices"][1] == {
        "role": "HalfWavePlate1",
        "control_type": "half_wave_plate",
        "friendly_name": "Lambda_2_Exp",
        "device": half_wave_name,
        "position": 100.0,
        "preset_positions": [0.0, 5.0, 10.0, 15.0, 20.0, 50.0, 100.0],
        "unit": "%",
        "minimum": 0.0,
        "maximum": 100.0,
        "state": "ON",
        "move_supported": True,
        "stop_supported": True,
        "hardware_connection_state": "READY",
        "initialization_state": "SUCCEEDED",
        "hardware_lifecycle_status": "wave plate ready",
        "disconnected": False,
        "ready": True,
    }
    flipper = next(
        item for item in snapshot["other_devices"] if item["role"] == "Shutter1"
    )
    assert flipper["position"] == 0.0
    assert flipper["commanded_flipper_state"] == "UP_BLOCKED"
    assert snapshot["manual_devices"] == [{
        "role": "TranslationStage1",
        "device": stage_name,
        "state": "ON",
        "axes": [{"axis": 3, "position": -700.0}],
        "move_supported": True,
        "hardware_connection_state": "READY",
        "initialization_state": "SUCCEEDED",
        "hardware_lifecycle_status": "OWIS ready",
        "disconnected": False,
        "ready": True,
    }]


def test_stopped_camera_image_read_does_not_restart_acquisition(monkeypatch):
    client, devices = _make_client(monkeypatch)
    camera_name = "manip/v0/stopped-camera"
    camera = FakeDevice(camera_name, attributes={
        "isgrabbing": False,
        "image": [[1, 2], [3, 4]],
        "cg": "{'X': 1, 'Y': 1}",
    })
    reads = []
    original_read = camera.read_attribute

    def tracked_read(attribute_name):
        reads.append(attribute_name)
        return original_read(attribute_name)

    camera.read_attribute = tracked_read
    devices[camera_name] = camera

    response = client.get(f"/api/camera/{camera_name}/image")
    payload = response.get_json()

    assert response.status_code == 409
    assert payload["grabbing"] is False
    assert payload["success"] is False
    assert reads == ["isgrabbing"]


def test_camera_image_can_include_current_camera_specific_contours(monkeypatch):
    client, devices = _make_client(monkeypatch)
    camera_name = "manip/v0/cam2_v0"
    devices[camera_name] = FakeDevice(camera_name, attributes={
        "isgrabbing": True,
        "image": [[1, 2], [3, 4], [5, 6], [7, 8], [9, 10], [11, 12]],
        "cg": "{'X': 1, 'Y': 1}",
        "center_gravity_threshold": 120,
        "width": 2,
        "height": 2,
    })
    metrics = importlib.import_module(
        "DeviceServers.control.laser_pointing.beam_metrics"
    )
    monkeypatch.setattr(
        metrics,
        "camera_contour_profile",
        lambda device, threshold: {
            "threshold": 20.0,
            "relative_heights": (0.03, 0.20, 0.75),
        },
    )
    monkeypatch.setattr(
        metrics,
        "beam_threshold_contours",
        lambda image, **settings: [{
            "relative_height": 0.20,
            "centre": [1.0, 1.0],
            "radius_px": 0.5,
            "points": [[0.5, 1.0], [1.5, 1.0]],
        }],
    )

    response = client.get(f"/api/camera/{camera_name}/image?contours=1")
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["contour_profile"] == {
        "threshold": 20.0,
        "relative_heights": [0.03, 0.20, 0.75],
    }
    assert payload["contours"] == [{
        "relative_height": 0.20,
        "centre": [1.0, 1.0],
        "radius_px": 0.5,
    }]
    assert payload["contour_error"] == ""


def test_integer_camera_arrays_convert_without_recursive_scalar_processing(monkeypatch):
    _make_client(monkeypatch)
    api = importlib.import_module('device_api')
    frame = np.array([[0, 255], [127, 64]], dtype=np.uint8)
    conversion = api.make_json_safe
    # The large camera path must not recurse once per pixel.
    monkeypatch.setattr(api, 'make_json_safe', lambda value: (_ for _ in ()).throw(AssertionError('scalar recursion')))
    assert conversion(frame) == [[0, 255], [127, 64]]
    assert conversion(frame.astype(np.float32)) == [[0.0, 255.0], [127.0, 64.0]]
    monkeypatch.setattr(api, 'make_json_safe', conversion)
    assert conversion(np.array([0.5, np.nan, np.inf])) == [0.5, None, None]


def test_camera_gaussian_png_contains_same_frame_fit_without_threshold_ring_fallback(monkeypatch):
    import json
    client, devices = _make_client(monkeypatch)
    name = 'manip/v0/gaussian-camera'
    y, x = np.indices((120, 140), dtype=float)
    gray = np.rint(7 + 180*np.exp(-0.5*(((x-73.4)/15)**2 + ((y-57.8)/10)**2))).astype(np.uint8)
    stacked = np.tile(gray, (3, 1)).astype(np.float32)
    camera = FakeDevice(name, attributes={'isgrabbing': True, 'image': stacked,
        'width': 140, 'height': 120, 'center_gravity_threshold': 15, 'cg': "{'X': 12, 'Y': 15}"})
    devices[name] = camera
    metrics = importlib.import_module('DeviceServers.control.laser_pointing.beam_metrics')
    monkeypatch.setattr(metrics, 'beam_threshold_contours', lambda *args, **kwargs: pytest.fail('Old threshold rings must not run'))
    response = client.get(f'/api/camera/{name}/image?format=png&contours=gaussian')
    assert response.status_code == 200
    assert response.mimetype == 'image/png'
    metadata = json.loads(response.headers['X-Camera-Metadata'])
    assert metadata['gaussian_fit']['valid']
    assert metadata['gaussian_fit']['centre'] == pytest.approx([73.4, 57.8], abs=0.3)
    assert len(metadata['contours']) == 7
    assert min(ring['relative_height'] for ring in metadata['contours']) >= .20
    assert all(ring['centre'] == metadata['gaussian_fit']['centre'] for ring in metadata['contours'])
    assert 'contours' not in metadata['gaussian_fit']
    assert not camera.command_calls


def test_png_camera_encoding_reuses_identical_pixels_and_invalidates_changes(monkeypatch):
    _make_client(monkeypatch)
    preview = importlib.import_module('camera_preview')
    preview._encode_rgb_png.cache_clear()
    source = np.zeros((6, 4), dtype=np.float32)
    first = preview.encode_preview_png(source, 4, 2)
    assert preview.encode_preview_png(source.copy(), 4, 2) == first
    assert preview._encode_rgb_png.cache_info().hits == 1
    source[0, 0] = 1
    assert preview.encode_preview_png(source, 4, 2)[1] != first[1]


def test_camera_symmetry_png_uses_same_frame_gaussian_and_compact_map(monkeypatch):
    client, devices = _make_client(monkeypatch)
    name = 'manip/v0/symmetry-camera'
    y, x = np.indices((120, 140), dtype=float)
    gray = np.rint(7+180*np.exp(-.5*(((x-73.4)/15)**2+((y-57.8)/10)**2))).astype(np.uint8)
    native = np.tile(gray, (3, 1)).astype(np.float32)
    camera = FakeDevice(name, attributes={'isgrabbing': True, 'image': native,
        'width': 140, 'height': 120, 'center_gravity_threshold': 15})
    devices[name] = camera
    response = client.get(f'/api/camera/{name}/image?format=png&contours=gaussian&symmetry=1')
    assert response.status_code == 200 and response.mimetype == 'image/png'
    header = response.headers['X-Camera-Metadata']
    assert len(header) < 8192
    data = json.loads(header)
    symmetry = data['elliptical_symmetry']
    assert symmetry['valid'], symmetry.get('reason')
    assert symmetry['centre'] == data['gaussian_fit']['centre']
    assert symmetry['symmetry_error_pct'] < 2
    assert symmetry['diagnostics']['map_rows'] == 13
    assert symmetry['diagnostics']['map_columns'] == 72
    assert 'relative_deviation' not in symmetry['diagnostics']
    assert not camera.command_calls


def test_cam2_gaussian_preview_honours_configured_threshold_instead_of_legacy_ring_floor(monkeypatch):
    client, devices = _make_client(monkeypatch)
    name='manip/v0/Cam2_V0'
    y,x=np.indices((120,120),dtype=float)
    gray=np.rint(1+180*np.exp(-.5*(((x-61)/29)**2+((y-60)/15)**2))).astype(np.uint8)
    devices[name]=FakeDevice(name,attributes={'isgrabbing':True,'image':np.tile(gray,(3,1)).astype(np.float32),
        'width':120,'height':120,'center_gravity_threshold':30})
    response=client.get(f'/api/camera/{name}/image?format=png&contours=gaussian')
    assert response.status_code==200
    data=json.loads(response.headers['X-Camera-Metadata'])
    assert data['contour_profile']['threshold']==30
    assert data['gaussian_fit']['valid'],data['contour_error']
    assert data['gaussian_fit']['centre']==pytest.approx([61,60],abs=.5)


@pytest.mark.parametrize('pattern', ['smooth', 'oscillatory', 'dark'])
def test_camera_radial_png_uses_the_current_native_roi_and_never_fake_gaussian_rings(monkeypatch, pattern):
    import json
    client, devices = _make_client(monkeypatch)
    name = 'manip/v0/radial-camera'
    y, x = np.indices((190, 210), dtype=float)
    r = np.hypot(x-99.3, y-86.8)
    signal = 120*np.exp(-.5*(r/25)**2)
    if pattern == 'oscillatory':
        signal *= 1+.38*np.cos(2*np.pi*r/10)
    gray = np.rint(7+signal).astype(np.uint8) if pattern != 'dark' else np.zeros_like(r, dtype=np.uint8)
    camera = FakeDevice(name, attributes={'isgrabbing': True, 'image': np.tile(gray, (3, 1)),
        'width': 210, 'height': 190, 'center_gravity_threshold': 15, 'cg': "{'X': 12, 'Y': 15}"})
    devices[name] = camera
    metrics = importlib.import_module('DeviceServers.control.laser_pointing.beam_metrics')
    monkeypatch.setattr(metrics, 'beam_threshold_contours', lambda *a, **k: pytest.fail('Threshold rings must not substitute for profile'))
    response = client.get(f'/api/camera/{name}/image?format=png&contours=radial')
    assert response.status_code == 200 and response.mimetype == 'image/png'
    metadata = json.loads(response.headers['X-Camera-Metadata'])
    fit = metadata['beam_centre']
    assert fit['method'] == 'radial_profile' and fit['estimator_version']
    if pattern == 'dark':
        assert not fit['valid'] and metadata['contour_error']
        assert not metadata['contours']
    else:
        assert fit['valid'], fit['reason']
        assert fit['profile_kind'] == pattern
        assert fit['centre'] == pytest.approx([99.3, 86.8], abs=.3)
        assert 2 <= len(fit['profile_radii_px']) <= 128
        assert len(fit['profile_intensity']) == len(fit['profile_radii_px'])
        assert not metadata['contour_error']
        assert all(c['model'] == 'radial_profile' and c['kind'] in ('bright', 'dark')
                   and c['centre'] == fit['centre'] for c in metadata['contours'])
        assert bool(metadata['contours']) == (pattern == 'oscillatory')
    assert not camera.command_calls


def test_png_camera_preview_preserves_native_roi_pixels_and_frame_identity(monkeypatch):
    from io import BytesIO
    from PIL import Image

    client, devices = _make_client(monkeypatch)
    name = 'manip/v0/png-camera'
    rgb = np.array([[[255, 0, 7], [6, 128, 3]], [[9, 10, 11], [12, 13, 14]]], dtype=np.uint8)
    stacked = rgb.transpose(2, 0, 1).reshape(6, 2).astype(np.float32)
    camera = FakeDevice(name, attributes={
        'isgrabbing': True, 'image': stacked, 'width': 2, 'height': 2,
        'cg': "{'X': 1, 'Y': 0}",
    })
    devices[name] = camera
    first = client.get(f'/api/camera/{name}/image?format=png')
    assert first.status_code == 200
    assert first.mimetype == 'image/png'
    assert first.headers['Cache-Control'] == 'no-store'
    np.testing.assert_array_equal(np.asarray(Image.open(BytesIO(first.data))), rgb)
    metadata = json.loads(first.headers['X-Camera-Metadata'])
    assert metadata['width'] == metadata['height'] == 2
    assert metadata['cg_position'] == {'X': 1, 'Y': 0}
    assert metadata['success'] is True
    second = client.get(f'/api/camera/{name}/image?format=png')
    assert first.headers['X-Camera-Frame-Id'] == second.headers['X-Camera-Frame-Id']
    stacked[0, 0] -= 1
    changed = client.get(f'/api/camera/{name}/image?format=png')
    assert first.headers['X-Camera-Frame-Id'] != changed.headers['X-Camera-Frame-Id']
    assert camera.command_calls == []


def test_png_preview_does_not_start_a_stopped_camera(monkeypatch):
    client, devices = _make_client(monkeypatch)
    name = 'manip/v0/png-stopped'
    camera = FakeDevice(name, attributes={'isgrabbing': False})
    devices[name] = camera
    response = client.get(f'/api/camera/{name}/image?format=png')
    assert response.status_code == 409
    assert response.get_json()['grabbing'] is False
    assert camera.command_calls == []


def test_png_preview_refuses_quantization_of_non_byte_scientific_data(monkeypatch):
    client, devices = _make_client(monkeypatch)
    name = 'manip/v0/scientific-frame'
    pixels = np.array([[0.25, 1024.0]] * 6, dtype=np.float32)
    devices[name] = FakeDevice(name, attributes={
        'isgrabbing': True, 'image': pixels, 'width': 2, 'height': 2,
    })
    response = client.get(f'/api/camera/{name}/image?format=png')
    assert response.status_code == 415
    legacy = client.get(f'/api/camera/{name}/image')
    assert legacy.status_code == 200
    assert legacy.get_json()['image'] == pixels.tolist()


def test_slow_unrelated_proxy_creation_does_not_block_camera_preview(monkeypatch):
    import threading

    client, devices = _make_client(monkeypatch)
    api = importlib.import_module('device_api')
    name = 'manip/v0/live-camera'
    devices[name] = FakeDevice(name, attributes={
        'isgrabbing': True, 'image': np.zeros((6, 2), dtype=np.float32), 'width': 2, 'height': 2,
    })
    api.DeviceManager.get_device(name)
    entered, release, completed = threading.Event(), threading.Event(), threading.Event()
    original_factory = api.tango_gateway.create_device_proxy
    failures, responses = [], []

    def delayed_factory(target):
        if target.endswith('/offline/device/1'):
            entered.set()
            assert release.wait(3)
            raise RuntimeError('offline')
        return original_factory(target)

    def unavailable_device():
        try:
            api.DeviceManager.get_device('offline/device/1')
        except Exception as error:
            failures.append(str(error))

    def preview_request():
        with client.application.test_client() as request_client:
            responses.append(request_client.get(f'/api/camera/{name}/image?format=png'))
        completed.set()

    monkeypatch.setattr(api.tango_gateway, 'create_device_proxy', delayed_factory)
    slow = threading.Thread(target=unavailable_device)
    fast = threading.Thread(target=preview_request)
    slow.start()
    try:
        assert entered.wait(1)
        fast.start()
        camera_completed_while_other_connection_blocked = completed.wait(1)
    finally:
        release.set()
        slow.join(3)
        if fast.ident is not None:
            fast.join(3)
    assert camera_completed_while_other_connection_blocked
    assert responses[0].status_code == 200
    assert failures and 'offline' in failures[0]
    assert not slow.is_alive() and not fast.is_alive()


def test_concurrent_cache_misses_construct_one_proxy_for_the_same_device(monkeypatch):
    import threading

    _make_client(monkeypatch)
    api = importlib.import_module('device_api')
    entered, release = threading.Event(), threading.Event()
    proxy = object()
    calls, results = [], []

    def factory(target):
        calls.append(target)
        entered.set()
        assert release.wait(2)
        return proxy

    monkeypatch.setattr(api.tango_gateway, 'create_device_proxy', factory)
    threads = [threading.Thread(target=lambda: results.append(api.DeviceManager.get_device('same/device/1'))) for _ in range(2)]
    for thread in threads:
        thread.start()
    try:
        assert entered.wait(1)
    finally:
        release.set()
        for thread in threads:
            thread.join(3)
    assert len(calls) == 1
    assert results == [proxy, proxy]
    assert all(not thread.is_alive() for thread in threads)


def test_camera_stop_command_confirms_stopped_state(monkeypatch):
    client, devices = _make_client(monkeypatch)
    camera_name = "manip/v0/grabbing-camera"
    camera = FakeDevice(camera_name, attributes={"isgrabbing": True})
    camera.get_command_list = lambda: ["start_grabbing", "stop_grabbing"]

    def command(command_name, args=None):
        camera.command_calls.append((command_name, args))
        if command_name == "stop_grabbing":
            camera.attributes["isgrabbing"] = False
        return 0

    camera.command_inout = command
    devices[camera_name] = camera

    response = client.post(
        f"/api/camera/{camera_name}/grabbing",
        json={"action": "stop"},
    )
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["grabbing"] is False
    assert payload["state_confirmed"] is True
    assert camera.command_calls == [("stop_grabbing", None)]


def test_camera_start_powers_on_an_off_camera_first(monkeypatch):
    client, devices = _make_client(monkeypatch)
    camera_name = "manip/v0/off-camera"
    camera = FakeDevice(camera_name, state="OFF", attributes={"isgrabbing": False})
    camera.get_command_list = lambda: [
        "turn_on", "start_grabbing", "stop_grabbing"
    ]

    def command(command_name, args=None):
        camera.command_calls.append((command_name, args))
        if command_name == "turn_on":
            camera._state = "ON"
        if command_name == "start_grabbing":
            camera.attributes["isgrabbing"] = True
        return 0

    camera.command_inout = command
    devices[camera_name] = camera

    response = client.post(
        f"/api/camera/{camera_name}/grabbing",
        json={"action": "start"},
    )
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["powered_on"] is True
    assert payload["grabbing"] is True
    assert payload["state_confirmed"] is True
    assert camera.command_calls == [
        ("turn_on", None),
        ("start_grabbing", None),
    ]
