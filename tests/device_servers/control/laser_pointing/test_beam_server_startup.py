"""Cold imports and first use with no Tango, Taurus or camera connections."""

import sys
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.refactor.pytest_module_isolation import isolated_test_modules


@pytest.fixture(autouse=True)
def cold_servers(monkeypatch):
    with isolated_test_modules(install_protocol_stubs=True):
        monkeypatch.setattr(sys, "path", sys.path.copy())
        for name in tuple(sys.modules):
            if name == "DeviceServers" or name.startswith("DeviceServers."):
                del sys.modules[name]
        monkeypatch.setitem(sys.modules, "pypylon", None)
        yield


def test_scipy_failure_surfaces_before_search_prepares_axes(monkeypatch):
    monkeypatch.setitem(sys.modules, "scipy.ndimage", None)
    from DeviceServers.control.laser_pointing import DS_LaserPointing, search_lifecycle

    assert "DeviceServers.control.laser_pointing.beam_radial" not in sys.modules
    assert DS_LaserPointing.RADIAL_CENTRE_VERSION == "radial_profile_v5"
    controller = SimpleNamespace(
        _validate_shape_alignment_layout=lambda config: None,
        _prepare_search_axes=lambda stages: pytest.fail("unexpected axis preparation"),
    )
    with pytest.raises(ImportError, match="scipy.ndimage"):
        search_lifecycle._prepare_search(controller, {}, False, False)


def test_basler_loads_analysis_before_grabbing_and_tolerates_missing_opencv(monkeypatch):
    monkeypatch.setitem(sys.modules, "cv2", None)
    from DeviceServers.cameras.basler import DS_Basler_camera as basler

    metrics = "DeviceServers.control.laser_pointing.beam_metrics"
    assert metrics not in sys.modules
    started = []
    camera = SimpleNamespace(
        IsOpen=lambda: True, IsGrabbing=lambda: False,
        StartGrabbing=lambda strategy: started.append((strategy, metrics in sys.modules)),
    )
    monkeypatch.setattr(basler, "pylon", SimpleNamespace(GrabStrategy_LatestImageOnly=1))
    warnings = []
    device = SimpleNamespace(
        camera=camera, latestimage=True, info=lambda *args: None, warn=warnings.append,
    )
    assert basler.DS_Basler_camera.start_grabbing_local(device) == 0
    assert started == [(1, True)]
    assert basler.cv2 is None
    assert basler.beam_visibility is sys.modules[metrics].beam_visibility
    basler.DS_Basler_camera.calc_cg(device, np.zeros((40, 40)))
    assert device.CG_position == {"X": 1024, "Y": 1024}
    assert not device.CG_valid and device.CG_area == 0.0
    assert warnings == ["OpenCV unavailable; center-of-gravity calculation skipped."]


def test_basler_first_centroid_preserves_archive_values():
    from DeviceServers.cameras.basler.DS_Basler_camera import DS_Basler_camera

    saved = []
    device = SimpleNamespace(
        cg_threshold=20,
        form_archive_data=lambda values, name, dt: (values.tolist(), name, dt),
        write_to_archive=saved.append,
    )
    y, x = np.indices((81, 81))
    image = 220.0 * np.exp(-((x - 37)**2 + (y - 42)**2) / 128)
    DS_Basler_camera.calc_cg(device, image)
    assert device.CG_valid
    assert device.CG_position == {"X": 37, "Y": 42}
    assert saved == [([[37, 42]], "cg_position", "uint16")]
