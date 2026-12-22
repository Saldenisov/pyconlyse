"""Loopback Tango + LImA Simulator. Never use a lab database, DCAM, or USB."""

import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.native_tango]


def test_streak_lima_corba_cycle():
    pytest.importorskip("lima")
    pytest.importorskip("tango.test_context")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "tests.integration.tango.test_lima_streak"],
        cwd=Path(__file__).resolve().parents[3],
        env=dict(os.environ, TANGO_HOST="127.0.0.1:1", PYTHONOPTIMIZE="0"),
        capture_output=True,
        text=True,
        timeout=50,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _cycle():
    import json

    import numpy as np
    import tango
    from DeviceServers.cameras.hamamatsu_streak.DS_HAMAMATSU_LIMA import (
        DS_HAMAMATSU_LIMA,
    )
    from tango.test_context import DeviceTestContext

    with DeviceTestContext(
        DS_HAMAMATSU_LIMA,
        host="127.0.0.1",
        device_name="vd2/camera/lima",
        properties={"detector_backend": "simulator"},
        timeout=15,
        debug=0,
    ) as proxy:
        proxy.set_timeout_millis(10000)
        assert proxy.ReadoutBackend == "LImA/simulator"
        for _ in range(2):
            proxy.OpenReadout()
            assert proxy.state() == tango.DevState.ON
            config = json.loads(proxy.ReadoutConfiguration())
            assert config["dark_only"] and config["serial"] == "SIM"
            for name in (
                "StartSynchronizedLiveAt",
                "StartSynchronizedLiveWithClosedShutterAt",
            ):
                with pytest.raises(tango.DevFailed, match="never access the physical"):
                    proxy.command_inout(name, "1 ms")
            assert proxy.LiveMcpGainMax == 0
            assert list(proxy.SetROI([0, 512, 0, 512, 2])) == [0, 512, 0, 512, 2, 2]
            proxy.ExposureMs = 10
            proxy.StartLive()
            try:
                assert (
                    proxy.state() == tango.DevState.RUNNING and proxy.AcquisitionActive
                )
                last, deadline = -1, time.monotonic() + 4
                while last < 5 and time.monotonic() < deadline:
                    encoding, packet = proxy.ReadPreviewFrame()
                    if packet:
                        assert encoding == "vd2-preview-v1"
                        stamp_us, index, width, height = struct.unpack_from(
                            "<qqHH", packet
                        )
                        assert index >= last and stamp_us >= 0
                        assert (width, height) == (256, 256)
                        assert len(packet) == 20 + width * height * 2
                        last = index
                    time.sleep(0.01)
                assert last >= 5
                assert proxy.RawFrame.dtype == np.uint16
            finally:
                proxy.StopLive()
            assert not proxy.AcquisitionActive
            proxy.CloseReadout()
            assert proxy.state() == tango.DevState.OFF


if __name__ == "__main__":
    os.environ["TANGO_HOST"] = "127.0.0.1:1"
    _cycle()
