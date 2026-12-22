"""Polling the VD2 display with synthetic paired and reduced frames."""

from base64 import b64decode
import struct
from unittest.mock import Mock, call

import numpy as np
import pytest

from tests.web import test_vd2_preview_cache as preview_cache
from web.backend import vd2_coordinator_preview as preview
from web.backend.vd2_preview_wire import scale_od

rig = preview_cache.rig


@pytest.mark.parametrize("span", [1, 50, 127, 1000])
def test_od_pixels_keep_original_rounding_and_nonfinite_mask(span):
    # Include values immediately adjacent to every half-level rounding boundary.
    mid = (np.arange(-127, 127, dtype=np.float32) + .5) * span / 127
    image = np.concatenate([
        mid, np.nextafter(mid, np.float32(-np.inf)), np.nextafter(mid, np.float32(np.inf)),
        np.array([-1e6, 1e6, 0, np.inf, -np.inf, np.nan], dtype=np.float32),
    ]).reshape(2, -1)
    original = image.tobytes()
    valid = np.isfinite(image)
    expected = np.zeros(image.shape, dtype=np.uint8)
    expected[valid] = np.rint(128 + 127 * np.clip(image[valid] / span, -1, 1)).astype(np.uint8)
    assert scale_od(image, span) == expected.tobytes()
    assert image.tobytes() == original


def test_counts_polls_defer_od_pixels_until_a_map_viewer_arrives(rig, monkeypatch):
    rig.state["live_display"]["paired"] = True
    render = Mock(wraps=scale_od)
    monkeypatch.setattr(preview, "scale_od", render)
    counts = "/vd2/preview?od_method=mean&od_average=1&od_roi=0,1,0,0"
    od = "/vd2/preview?od_method=mean&display=od&od_roi=0,1,0,0"
    first = rig.client.get(counts).json
    assert first["od_profiles"]["spectrum"] == [301.03, 301.03]
    assert b64decode(first["pixels_b64"]) == bytes([0, 254])
    render.assert_not_called()

    mapped = rig.client.get(od).json
    assert b64decode(mapped["pixels_b64"]) == bytes([255, 255])
    assert mapped["od_profiles"] == first["od_profiles"]
    assert rig.client.get(od).json == mapped
    assert rig.client.get(counts).json == first
    render.assert_called_once()
    assert rig.reader.ReadOpticalDensityFrames.call_args_list == [call([1, 1, 0, 2, 1])] * 4
    assert rig.reader.ReadPreviewFrame.call_count == 2


def test_invalid_pairs_still_report_missing_profiles_before_map_render(rig):
    rig.state["live_display"]["paired"] = True
    rig.reader.ReadOpticalDensityFrames.return_value = (
        "vd2-od-means-v1", rig.header + struct.pack("<ffff", 0, 10, 20, 0),
    )
    counts = rig.client.get("/vd2/preview?od_method=mean&od_average=1&od_roi=0,1,0,0").json
    assert counts["od_profiles"]["spectrum"] == [None, None]
    assert "positive ABS and BASE" in counts["od_profile_message"]
    mapped = rig.client.get("/vd2/preview?od_method=mean&display=od").json
    assert mapped["display_message"] == counts["od_profile_message"]
    assert b64decode(mapped["pixels_b64"]) == bytes(2)
