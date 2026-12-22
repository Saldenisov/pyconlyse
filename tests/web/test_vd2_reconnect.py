import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Blueprint, Flask, jsonify

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
from vd2_reconnect import install_reconnect, reconnect_kymera, _reconnect


def kymera():
    proxy = Mock()
    proxy.state.return_value = "ON"
    readings = dict(shutter="Closed", exit_mirror="Front", wavelength_nm=550.0, grating=1, active_input_slit_um=100)
    proxy.read_attribute.side_effect = lambda name: SimpleNamespace(value=readings[name])
    return proxy


def test_healthy_kymera_uses_actual_reads_without_reset():
    device = kymera()
    assert reconnect_kymera(device) == ("Closed", "Front")
    device.command_inout.assert_not_called()


def test_stale_handle_despite_on_reopens_once_and_verifies():
    device = kymera()
    device.state.side_effect = ["ON", "ON", "OFF", "ON"]
    device.read_attribute.side_effect = [
        RuntimeError("20201 SHAMROCK_COMMUNICATION_ERROR"),
        SimpleNamespace(value="Closed"), SimpleNamespace(value="Front")]
    assert reconnect_kymera(device) == ("Closed", "Front")
    assert [c.args for c in device.command_inout.call_args_list] == [("turn_off",), ("turn_on",)]
    device.set_timeout_millis.assert_called_once_with(240000)


def test_reconnect_after_tango_has_already_released_usb():
    device = kymera()
    device.state.side_effect = ["ON", "FAULT", "ON"]
    device.read_attribute.side_effect = [
        RuntimeError("Kymera must be powered and initialized through Tango"),
        SimpleNamespace(value="Open"), SimpleNamespace(value="Front")]
    assert reconnect_kymera(device) == ("Open", "Front")
    device.command_inout.assert_called_once_with("turn_on")


def test_tango_timeout_does_not_restart_or_replay():
    device = kymera()
    device.read_attribute.side_effect = RuntimeError("API_DeviceTimedOut")
    with pytest.raises(RuntimeError, match="API_DeviceTimedOut"):
        reconnect_kymera(device)
    device.command_inout.assert_not_called()


def test_camera_opens_usb_without_reconfiguring_parked_dcam():
    head, dcam = Mock(), Mock()
    head.command_inout.return_value = "Operate"
    dcam.state.return_value = "ON"
    dcam.read_attribute.return_value.value = False
    devices = {"vd2/head/c13410": head, "dcam": dcam}
    answer = _reconnect(SimpleNamespace(VD2_COORDINATOR_CCD="dcam"), "camera", lambda name, _: devices[name], {})
    assert "Operate" in answer["message"]
    head.command_inout.assert_called_once_with("ReadMode")
    dcam.command_inout.assert_not_called()
    dcam.read_attribute.return_value.value = True
    with pytest.raises(RuntimeError):
        _reconnect(SimpleNamespace(VD2_COORDINATOR_CCD="dcam"), "camera", lambda name, _: devices[name], {})
    head.command_inout.assert_called_once()


def test_dg_no_output_writes():
    device = Mock()
    device.state.return_value = "ON"
    device.command_inout.side_effect = ["Recovered", "SRS,DG645,1"]
    _reconnect(SimpleNamespace(DG645_DEVICE="dg"), "timing", lambda *_: device, {})
    assert [c.args for c in device.command_inout.call_args_list] == [("recover",), ("scpi_query","*IDN?")]


def test_arduino_monitor_only():
    lamp = Mock()
    lamp.reconnect_monitor.return_value = {"connected":True, "mode":"automatic"}
    _reconnect(SimpleNamespace(_flash_lamp=lamp), "arduino", None, {})
    lamp.reconnect_monitor.assert_called_once()
    lamp.set_manual.assert_not_called()


def test_protected_route_excludes_active_experiments_and_unknown_devices(monkeypatch):
    app = Flask(__name__)
    bp = Blueprint("vd2", __name__)
    coord = Mock()
    device = kymera()
    proxy = Mock(side_effect=lambda name,_: {"controller":coord,"ky":device}[name])
    api = SimpleNamespace(VD2_COORDINATOR_DEVICE="controller",VD2_COORDINATOR_CCD="ccd", DG645_DEVICE="dg",
        KYMERA_DEVICE="ky",_flash_lamp=SimpleNamespace(target="tcp:gate"),_target=lambda *args:args,
        pump_probe_vd2_api=bp, _mutation_payload=lambda _:({},None), _serialized_vd2_mutation=lambda fn:fn,
        _approval_or_response=lambda *_:(jsonify(success=False),428), _protocol_hardware_phase=lambda:"idle")
    state=dict(prepared=True,phase="live",state="RUNNING")
    install_reconnect(api,proxy,lambda _:dict(success=True,coordinator=state))
    app.register_blueprint(bp)
    client=app.test_client()
    path="/reconnect/spectrograph"
    assert client.post("/reconnect/arbitrary").status_code == 404
    assert client.post(path).status_code == 428
    proxy.assert_not_called()
    api._approval_or_response=lambda *_:None
    assert client.post(path).status_code == 409
    device.read_attribute.assert_not_called()
    state.update(phase="idle",state="ON")
    monkeypatch.setitem(sys.modules,"pump_probe_v0_api",SimpleNamespace(v0_uses_dg645=lambda device:False))
    result=client.post(path)
    assert result.status_code==200 and "550 nm" in result.json["reconnection"]["message"]
    coord.command_inout.assert_called_once_with("RefreshInstrumentValues")
    coord.command_inout.reset_mock()
    state.update(phase="fault",state="FAULT",frames=0,values=dict(dg_output="Standby", delay_burst_mode="Off"),
                 error="ShamrockGetShutter SHAMROCK_COMMUNICATION_ERROR attribute shutter. Could not stop VD2. Kymera: 20201")
    coord.state.return_value="RUNNING"
    assert client.post(path).status_code==409
    coord.state.return_value="FAULT"
    state["values"]["dg_output"]="On"
    assert client.post(path).status_code==409
    state["values"]["dg_output"]="Standby"
    assert client.post("/reconnect/timing").status_code==409
    coord.command_inout.assert_not_called()
    def recover(command):
        if command=="StopLive":
            state.update(state="ON",phase="idle",error="")
    coord.command_inout.side_effect=recover
    result=client.post(path)
    assert result.status_code==200 and result.json["coordinator"]["phase"]=="idle"
    assert [c.args for c in coord.command_inout.call_args_list]==[("RefreshInstrumentValues",),("StopLive",)]
    state.update(phase="fault", state="FAULT", error="Kymera must be powered and initialized through Tango")
    state["preview_configuration_pending"] = True
    assert client.post(path).status_code == 409
    state["preview_configuration_pending"] = False
    assert client.post(path).status_code == 200
    assert state["phase"] == "idle"
    api._protocol_hardware_phase=lambda:"acquiring"
    assert client.post(path).status_code==409
