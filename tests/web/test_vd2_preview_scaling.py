"""Offline VD2 rolling-average and OD display conversions."""

from base64 import b64decode
from unittest.mock import Mock, call

import numpy as np
import pytest

from DeviceServers.cameras.hamamatsu_streak.live_display import LIVE_DISPLAY_HEADER
from tests.web import test_vd2_preview_cache as preview_cache
from web.backend.vd2_preview_wire import scale_average, scale_od


rig = preview_cache.rig


@pytest.mark.parametrize("shape", [(103, 641), (2, 33_001), (508, 640)])
def test_live_pixels_match_full_frame_arithmetic_across_partial_blocks(shape):
    image = np.random.default_rng(42).uniform(10, 1000, size=shape).astype("<f4")
    # Include fractional counts and place the extrema at opposite ends.
    image[0, 0], image[-1, -1] = .25, 4095.75
    image.setflags(write=False)
    low, high = float(image.min()), float(image.max())
    expected = ((image - low) * (255.0 / (high - low))).astype(np.uint8)
    assert scale_average(image, low, high) == expected.tobytes()

    od = image - 500
    od[0, :3] = np.nan, np.inf, -np.inf
    od[-1, -1] = np.nan
    od.setflags(write=False)
    valid = np.isfinite(od)
    expected = np.zeros(shape, dtype=np.uint8)
    expected[valid] = np.rint(128 + 127 * np.clip(od[valid] / 250, -1, 1))
    assert scale_od(od, 250) == expected.tobytes()


def test_reduced_preview_rechecks_phase_and_gain_on_reconnect(rig):
    rig.state["live_display"]["paired"] = True
    rig.state["operating_mcp_gain"] = 17
    commands = Mock()
    commands.attach_mock(rig.coordinator.command_inout, "coordinator")
    commands.attach_mock(rig.reader.ReadLiveDisplay, "live")
    header = LIVE_DISPLAY_HEADER.pack(100, 8, 2, 1, 2)
    rig.reader.ReadLiveDisplay.side_effect = [
        ("vd2-live-display-v1", header + np.array([4.5, 4.5], dtype="<f4").tobytes()),
        ConnectionError("offline"),
        ("vd2-live-display-v1", header + np.array([12, 3], dtype="<f4").tobytes()),
    ]
    url = "/vd2/preview?average=2"
    assert rig.client.get("/vd2/state").json["values"]["operating_mcp_gain"] == 17
    first = rig.client.get(url).json
    assert b64decode(first["pixels_b64"]) == bytes(2)
    assert first["maximum"] == 0
    assert rig.client.get(url).status_code == 503
    rig.state["operating_mcp_gain"] = 23
    rig.paired.status.return_value["first_map_with_electrons"] = True
    assert rig.client.get("/vd2/state").json["values"]["operating_mcp_gain"] == 23
    latest = rig.client.get(url).json
    assert b64decode(latest["pixels_b64"]) == bytes([255, 0])
    assert latest["maximum"] == 255 and latest["peak_counts"] == 12
    assert commands.mock_calls == [
        call.coordinator("GetState"), call.coordinator("GetState"),
        call.live([2, 0, 0, 2]), call.live([2, 0, 0, 2]),
        call.coordinator("GetState"), call.coordinator("GetState"),
        call.live([2, 0, 1, 2]),
    ]
