"""Optional LImA 1.11 Windows qualification. Only Simulator opens a camera."""

import time

import pytest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("name", ["andor", "hamamatsu"])
def test_lima_plugin_imports_without_opening_a_camera(name):
    pytest.importorskip("lima.core")
    # If LImA is present, a missing camera plugin or SDK is a real test failure.
    from importlib import import_module

    plugin = import_module("lima." + name)
    assert plugin.Interface
    for method in ("getTrigMode", "setTrigMode", "prepareAcq", "startAcq", "stopAcq"):
        assert callable(getattr(plugin.Camera, method))


def test_lima_simulator_restarts_and_transfers_frames():
    core = pytest.importorskip("lima.core")
    from lima import simulator

    camera = simulator.Camera()
    interface = simulator.Interface(camera)
    control = core.CtControl(interface)
    acquisition = control.acquisition()
    acquisition.setAcqNbFrames(10)
    acquisition.setAcqExpoTime(0.01)
    acquisition.setTriggerMode(core.TrigMode.IntTrig)
    for _ in range(2):
        control.prepareAcq()
        try:
            control.startAcq()
            deadline = time.monotonic() + 5
            while (
                control.getStatus().ImageCounters.LastImageReady < 9
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            assert control.getStatus().ImageCounters.LastImageReady == 9
            frame = control.ReadImage(9)
            assert frame.buffer.ndim == 2 and frame.buffer.size > 0
        finally:
            control.stopAcq()
        assert control.getStatus().AcquisitionStatus == core.AcqStatus.AcqReady
