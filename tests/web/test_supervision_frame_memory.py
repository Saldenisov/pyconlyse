"""Numerical and lifetime checks on local SuperVision camera observations."""

import base64

import numpy as np
import pytest
from web.backend import supervision_diagnostics as diag


def _reference(image, threshold):
    weights = np.maximum(image.astype(np.float64) - threshold, 0)
    return (
        np.count_nonzero(weights),
        weights.sum(),
        weights.sum(axis=0),
        weights.sum(axis=1),
    )


@pytest.mark.parametrize("threshold", [0.0, 3.5, 24.8608, 254.5, 255.0])
@pytest.mark.parametrize(
    "shape", [(2, 2), (509, 641), (576, 768), (3, 65537), (65537, 3)]
)
def test_spot_profiles_preserve_full_frame_reductions(threshold, shape):
    image = np.random.default_rng(42).integers(256, size=shape, dtype=np.uint8)
    image[0, :] = 255
    image[:, 0] = 255
    image[1, 1] = 0
    expected = _reference(image, threshold)
    image.setflags(write=False)
    actual = diag._spot_profiles(image, threshold, float(image.max()))
    assert actual[:2] == expected[:2]
    for profile, full in zip(actual[2:], expected[2:]):
        assert profile.dtype == full.dtype
        assert profile.tobytes() == full.tobytes()


@pytest.mark.parametrize("level", [0, 9, 255])
def test_uniform_field_does_not_allocate_weights(monkeypatch, level):
    image = np.full((288, 384), level, dtype=np.uint8)
    monkeypatch.setattr(
        diag.np, "subtract", lambda *a, **k: pytest.fail("unexpected weight array")
    )
    result = diag.analyse_u8(image.tobytes(), 384, 288)
    assert not result["valid"]
    assert result["total_intensity"] == result["foreground_fraction"] == 0
    assert result["x"] is result["y"] is None
    assert result["profiles"] == {"x": [0.0] * 384, "y": [0.0] * 288}


def test_quiet_beam_strips_preserve_centroid_and_skip_empty_rows(monkeypatch):
    image = np.full((576, 768), 10, dtype=np.uint8)
    image[0] = image[:, 0] = 11
    image[-1] = 10
    image[221:340, 90:113] = 255
    image[-2, 300:303] = 171
    sizes = []
    subtract = diag.np.subtract

    def bounded(block, *args, **kwargs):
        sizes.append(block.size)
        return subtract(block, *args, **kwargs)

    monkeypatch.setattr(diag.np, "subtract", bounded)
    result = diag.analyse_u8(image.tobytes(), 768, 576)
    assert result["threshold"] == 13.5
    assert sizes and max(sizes) <= 32768 and sum(sizes) < image.size
    count, total, px, py = _reference(image, result["threshold"])
    assert result["foreground_fraction"] == count / image.size
    assert result["total_intensity"] == total
    assert result["profiles"] == {"x": px.tolist(), "y": py.tolist()}
    assert result["x"] == np.dot(px, np.arange(768)) / total
    assert result["y"] == np.dot(py, np.arange(576)) / total


CAMERA_ID = "ni1409:2"


def _observation(sequence=1):
    image = np.zeros((8, 8), dtype=np.uint8)
    image[2:5, 1:4] = 230
    return dict(
        owner="supervision",
        session_id="a" * 32,
        available=True,
        stale=False,
        age_seconds=0.0,
        frame=dict(
            channel=2,
            sequence=sequence,
            encoding="base64_raw_row_major",
            width=8,
            height=8,
            pixel_type="U8",
            source="python_supervision_ni1409",
            processing="raw",
            simulated=False,
            capture_session_id="b" * 32,
            observed_utc="2026-01-01T00:00:00+00:00",
            data=base64.b64encode(image).decode("ascii"),
        ),
    )


@pytest.mark.parametrize(
    "change", [{"stale": True}, {"available": False}, {"age_seconds": 2.1}]
)
def test_stale_duplicate_blocks_centroid_and_reference_until_next_frame(change):
    now = [0.0]
    service = diag.DiagnosticsService(lambda _: None, None, clock=lambda: now[0])
    first = service.observe(CAMERA_ID, _observation())
    assert first["current"]["valid"]
    now[0] = 0.1
    row = service.observe(CAMERA_ID, dict(_observation(), **change))
    assert row["current"]["quality"] == "STALE"
    assert row["current"]["x"] is row["current"]["y"] is None
    assert row["current"]["age_seconds"] >= change.get("age_seconds", 0.1)
    assert not service.observe(CAMERA_ID, _observation())["current"]["valid"]
    assert not service.snapshot(CAMERA_ID)["cameras"][0]["current"]["valid"]
    assert len(service.pending) == len(service.recent[CAMERA_ID]) == 1
    with pytest.raises(diag.ObservationConflict, match="expired"):
        service.save_reference(
            dict(
                camera_id=CAMERA_ID,
                frame_identity=first["frame_identity"],
                expected_revision=0,
                radius_px=2.0,
            )
        )
    assert service.observe(CAMERA_ID, _observation(2))["current"]["valid"]


def test_duplicate_age_never_decreases_and_returned_profiles_are_private():
    now = [0.0]
    service = diag.DiagnosticsService(lambda _: None, None, clock=lambda: now[0])
    first = service.observe(CAMERA_ID, _observation())
    expected = first["profiles"]["x"].copy()
    first["profiles"]["x"].clear()
    now[0] = 0.25
    older = dict(_observation(), age_seconds=1.5)
    second = service.observe(CAMERA_ID, older)
    assert second["profiles"]["x"] == expected
    assert second["current"]["age_seconds"] == 1.5
    second["profiles"]["x"][0] = -1
    now[0] = 0.5
    assert service.observe(CAMERA_ID, _observation())["current"]["age_seconds"] == 1.75
    now[0] = 0.75
    current = service.snapshot(CAMERA_ID)["cameras"][0]
    assert current["profiles"]["x"] == expected
    assert current["current"]["quality"] == "STALE"
    assert "raw" not in service.latest[CAMERA_ID]["data"]
    assert "profiles" not in service.recent[CAMERA_ID][-1]["metrics"]


def test_duplicate_identity_with_different_pixels_still_rejected():
    service = diag.DiagnosticsService(lambda _: None, None)
    service.observe(CAMERA_ID, _observation())
    changed = _observation()
    changed["frame"]["data"] = base64.b64encode(bytes(64)).decode("ascii")
    with pytest.raises(diag.ObservationConflict, match="different pixels"):
        service.observe(CAMERA_ID, changed)
