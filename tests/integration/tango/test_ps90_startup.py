"""Loopback PS90 startup on a file-backed Tango server with an in-memory bridge."""

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.native_tango]


def test_scheduled_setup_with_active_clients(tmp_path):
    pytest.importorskip("tango.test_context")
    config = tmp_path / "omniORB.cfg"
    config.touch()
    result = subprocess.run(
        [sys.executable, "-B", "-m", "tests.integration.tango.test_ps90_startup"],
        cwd=Path(__file__).resolve().parents[3],
        env=dict(os.environ, TANGO_HOST="127.0.0.1:1", OMNIORB_CONFIG=str(config), PYTHONOPTIMIZE="0"),
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout)


def _run():
    assert os.environ["TANGO_HOST"] == "127.0.0.1:1"
    assert Path(os.environ["OMNIORB_CONFIG"]).read_bytes() == b""
    import tango
    from tango.test_context import DeviceTestContext
    from DeviceServers.base.power_dependency import PowerDependencyState
    from DeviceServers.motion.owis.DS_OWIS_PS90 import DS_OWIS_PS90
    from owis_ps90_tcp import OwisPS90TCP
    from tests.device_servers.motion.test_ps90_startup_sequence import Clock, StartupBridge, axis_sequence

    started = Event()
    finished = Event()

    class SlowBridge(StartupBridge):
        def sendall(self, data):
            super().sendall(data)
            if data == b"AXIS1=1\r":
                self.start = time.monotonic()
                started.set()

        def recv(self, size):
            if self.pending and self.timeout and self.commands[-1] != "?SERNUM" and not finished.is_set():
                time.sleep(0.19)
            return super().recv(size)

    wire = SlowBridge(Clock())
    wire.registers.update(SERNUM="123", CNT1="0", CNT2="0", CNT3="0")

    def connect(controller):
        controller._socket = wire
        return True

    OwisPS90TCP.connect = connect
    DS_OWIS_PS90._read_power_dependency_state = lambda _: PowerDependencyState(True, True, "PDU")
    DS_OWIS_PS90.TangoClassClass.pipe_list = {}
    axes = {
        axis: dict(
            wait_time=1, limit_min=-10, limit_max=10, preset_positions=[], real_pos=0,
            pitch=1, revolution=200, gear_ratio=1, speed=axis, acceleration=4000,
            device_name=f"simulated/axis/{axis}", friendly_name=f"axis{axis}",
        )
        for axis in (1, 2, 3)
    }
    props = dict(
        archive_enabled=0, device_id="test", friendly_name="loopback",
        serial_number=123, controller_ip="simulator", transport="tcp",
        delay_lines_parameters=json.dumps(axes), power_dependency_device="simulated/pdu/1",
        power_dependency_output_id=1, power_dependency_auto_turn_on=1,
        power_dependency_poll_interval_s=0.2, power_on_settle_seconds=0.5,
    )
    context = DeviceTestContext(DS_OWIS_PS90, properties=props, host="127.0.0.1", timeout=15)
    with context as proxy:
        proxy.set_source(tango.DevSource.DEV)
        proxy.set_timeout_millis(3000)
        assert started.wait(5), (proxy.state(), proxy.last_error)
        deadline = time.monotonic() + 16

        def poll():
            with tango.EnsureOmniThread():
                client = tango.DeviceProxy(context.get_device_access())
                client.set_timeout_millis(3000)
                client.set_source(tango.DevSource.DEV)
                count = 0
                while not finished.is_set() and time.monotonic() < deadline:
                    client.command_inout("get_controller_status")
                    count += 1
                    finished.wait(0.05)
                return count

        latencies = []
        with ThreadPoolExecutor(max_workers=1) as pool:
            polling = pool.submit(poll)
            try:
                with pytest.raises(tango.DevFailed, match="read denied"):
                    proxy.command_inout("read_position_axis", 1)
                while time.monotonic() < deadline:
                    before = time.monotonic()
                    state = proxy.state()
                    latencies.append(time.monotonic() - before)
                    if state == tango.DevState.ON:
                        break
                    assert state == tango.DevState.STANDBY, (state, proxy.last_error)
                    time.sleep(0.03)
                assert state == tango.DevState.ON
                elapsed = time.monotonic() - wire.start
            finally:
                finished.set()
            polls = polling.result()
        expected = ["?SERNUM", *axis_sequence(1), *axis_sequence(2), *axis_sequence(3)]
        assert wire.commands[:len(expected)] == expected
        assert proxy.initialization_state == "SUCCEEDED"
        assert proxy.hardware_connection_state == "READY"
        assert proxy.read_position_axis(1) == 0
        assert elapsed >= 5.7 and len(latencies) > 2 and max(latencies) < 3 and polls > 1
        print(f"Setup through ON {elapsed:.3f}s, {len(latencies)} State calls, "
              f"max {max(latencies):.3f}s, {polls} controller polls")


if __name__ == "__main__":
    _run()
