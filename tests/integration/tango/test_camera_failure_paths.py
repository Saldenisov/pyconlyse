"""Real CORBA calls to file-backed Tango servers, with no lab database or hardware."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.native_tango]


@pytest.mark.parametrize("case", ["andor", "power", "dcam"])
def test_camera_failure_path(case):
    # Each Tango Util and its device class metadata must live in its own process.
    pytest.importorskip("tango.test_context")
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "tests.integration.tango.test_camera_failure_paths",
            case,
        ],
        cwd=Path(__file__).resolve().parents[3],
        env=dict(os.environ, TANGO_HOST="127.0.0.1:1", PYTHONOPTIMIZE="0"),
        capture_output=True,
        text=True,
        timeout=40,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _andor(*, power=False):
    import tango
    from DeviceServers.cameras.andor.DS_ANDOR_CCD import DS_ANDOR_CCD
    from tango.test_context import DeviceTestContext

    camera = Mock()
    camera.get_device_info.return_value = SimpleNamespace(
        serial_number=1, head_model="Newton"
    )
    camera.get_trigger_mode.return_value = "int"
    camera.get_detector_size.return_value = (1064, 256)
    camera.get_data_dimensions.return_value = (2, 1064)
    camera.get_exposure.return_value = 0.01
    camera.get_cycle_timings.return_value = SimpleNamespace()
    camera.get_amp_mode.return_value = (0, 0, 0, 0)
    camera.get_read_mode.return_value = "multi_track"
    camera.get_acquisition_mode.return_value = "cont"
    camera.get_temperature.return_value = 20
    camera.get_temperature_setpoint.return_value = 20
    camera.is_cooler_on.return_value = False

    def set_mode(value):
        if value == "software":
            raise RuntimeError("SDK rejected trigger")
        camera.get_trigger_mode.return_value = value
        return value

    camera.set_trigger_mode.side_effect = set_mode
    DS_ANDOR_CCD._create_camera = Mock(return_value=camera)
    # Tango's file database lacks support for the inherited read_info_ds pipe.
    DS_ANDOR_CCD.TangoClassClass.pipe_list = {}
    props = dict(
        parameters='{"Acquisition_Controls":{"TriggerMode":1}}',
        device_id="test",
        friendly_name="test",
        archive_enabled=0,
    )
    if power:
        props.update(
            power_dependency_device="test/pdu/1",
            power_dependency_output_id=1,
            power_dependency_poll_interval_s=60,
            power_dependency_auto_turn_on=0,
        )
        pdu = Mock()
        pdu.read_attribute.return_value = SimpleNamespace(value=[1])
        DS_ANDOR_CCD._power_dependency_proxy = lambda self, name: pdu
    with DeviceTestContext(
        DS_ANDOR_CCD, properties=props, host="127.0.0.1", timeout=12
    ) as device:
        device.set_source(tango.DevSource.DEV)
        device.turn_on()
        assert device.state() == tango.DevState.ON, device.last_error
        assert device.trigger_mode == 1
        if power:
            pdu.read_attribute.side_effect = TimeoutError("DbImportDevice timeout")
            device.get_controller_status()
            assert device.hardware_connection_state == "POWER_STATUS_UNAVAILABLE"
            assert device.state() == tango.DevState.ON
            with pytest.raises(tango.DevFailed, match="power is not confirmed"):
                device.trigger_mode = 10
            pdu.read_attribute.side_effect = None
            device.get_controller_status()
            assert device.hardware_connection_state == "CONNECTED"
            assert device.state() == tango.DevState.ON
            camera.close.assert_not_called()
            DS_ANDOR_CCD._create_camera.assert_called_once()
            pdu.read_attribute.side_effect = [
                SimpleNamespace(value=[1]),
                SimpleNamespace(value=[0]),
            ]
            device.get_controller_status()
            assert device.hardware_connection_state == "POWER_OFF"
            assert device.state() == tango.DevState.OFF
            camera.close.assert_called_once_with()
            return
        device.trigger_mode = 12
        assert device.trigger_mode == 12
        with pytest.raises(tango.DevFailed, match="Unsupported Andor trigger"):
            device.trigger_mode = 99
        assert device.trigger_mode == 12
        with pytest.raises(tango.DevFailed, match="SDK rejected trigger"):
            device.trigger_mode = 10
        assert device.trigger_mode == 12
        device.trigger_mode = 1
        assert device.trigger_mode == 1
        device.turn_off()
        assert device.state() == tango.DevState.OFF


def _dcam():
    from importlib import import_module

    import tango
    from tango.test_context import DeviceTestContext
    from tests.unit.test_hamamatsu_dcam_tango import FakeCamera

    dcam = import_module("DeviceServers.cameras.hamamatsu_streak.DS_HAMAMATSU_DCAM")
    camera = FakeCamera()
    dcam.open_readout = lambda: (
        camera,
        SimpleNamespace(model=dcam.READOUT_MODEL, serial_number="mock"),
    )
    dcam.SDK_TIMEOUT_S = 0.15
    start = camera.start_acquisition
    release = threading.Event()
    started = threading.Event()

    def late_start(**kwargs):
        assert release.wait(5)
        start(**kwargs)
        started.set()

    camera.start_acquisition = late_start
    with DeviceTestContext(
        dcam.DS_HAMAMATSU_DCAM, host="127.0.0.1", timeout=12
    ) as device:
        device.set_timeout_millis(3000)
        device.OpenReadout()
        try:
            with pytest.raises(tango.DevFailed, match="timed out"):
                device.StartLive()
        finally:
            release.set()
        assert started.wait(2)
        deadline = time.monotonic() + 3
        while (
            "Acquisition stopped" not in device.status() and time.monotonic() < deadline
        ):
            time.sleep(0.02)
        assert "Acquisition stopped" in device.status()
        assert device.state() == tango.DevState.FAULT and not camera.running
        device.CloseReadout()
        assert device.state() == tango.DevState.OFF and camera.closed


if __name__ == "__main__":
    os.environ["TANGO_HOST"] = "127.0.0.1:1"
    {"andor": _andor, "power": lambda: _andor(power=True), "dcam": _dcam}[sys.argv[1]]()
