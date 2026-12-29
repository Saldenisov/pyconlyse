"""Lifetime and numeric invariants for the VD2 display path, without camera I/O."""

import base64
import gc
import weakref

from flask import Flask
import numpy as np
import pytest

from DeviceServers.cameras.hamamatsu_streak import live_display as camera
from web.backend.vd2_alignment_readout import AlignmentReadout
from web.backend.vd2_coordinator_preview import PreviewCache
from web.backend.vd2_live_od import calculate_display_od, unpack_display
from web.backend.vd2_preview_wire import PREVIEW_PNG_TYPE


def _metadata(index):
    return dict(width=2, height=2, calibration={"width": 2, "height": 2},
                received_at=str(index), stream_state="acquiring")


def test_past_detector_frames_are_bounded_and_released_after_stop():
    source = AlignmentReadout()
    frames = []
    for i in range(100):
        pixels = np.full((2, 2), i, dtype=np.uint16)
        frames.append(weakref.ref(pixels))
        source.observe(_metadata(i), i / 10, pixels)
    del pixels
    source.unavailable()
    assert sum(ref() is not None for ref in frames) == 24
    source.end_stream()
    assert all(ref() is None for ref in frames)
    with pytest.raises(LookupError):
        source.read("99", (0, 1, 0, 100), None)


def test_decoding_legacy_alignment_drops_encoded_copy_without_changing_shared_payload():
    class Encoded(str):
        pass

    source = AlignmentReadout()
    data = bytes(range(4))
    payload = dict(_metadata(1), pixels_b64=Encoded(base64.b64encode(data).decode()))
    original = weakref.ref(payload["pixels_b64"])
    source.observe(payload, 1)
    assert source._frames[0].pixels.tobytes() == data
    assert payload["pixels_b64"] is original()
    del payload
    assert original() is None
    assert source._frames[0].pixels.tobytes() == data


@pytest.mark.parametrize("release", ["clear", "clear_frames", "invalidate_od"])
def test_wire_variants_release_metadata_without_invalidating_inflight_response(release):
    class Payload(dict):
        pass

    cache = PreviewCache()
    payload = Payload(received_at="frame", width=2, height=2)
    ref = weakref.ref(payload)
    with Flask(__name__).test_request_context(headers={"Accept": PREVIEW_PNG_TYPE}):
        response = cache.respond(payload, bytes(range(4)))
        del payload
        assert ref() is not None
        getattr(cache, release)()
        gc.collect()
        assert ref() is None
        assert b"PNG" in response.data


@pytest.mark.parametrize("count", [1, 3, 10, 16])
def test_detector_pair_means_match_stack_with_no_frame_stack(monkeypatch, count):
    rng = np.random.default_rng(59)
    data = rng.integers(0, 65536, size=(2 * count, 35, 18), dtype="uint16")
    data[:, 0] = 65535
    usable = [(i, (100 * i, i, image)) for i, image in enumerate(data, 1)]
    expected = np.stack([np.mean(data[i::2], axis=0, dtype=np.float32) for i in (1, 0)])
    monkeypatch.setattr(camera.np, "stack", lambda *_a, **_kw: pytest.fail("stacked frames"))
    monkeypatch.setattr(camera.np, "mean", lambda *_a, **_kw: pytest.fail("stacked frames"))
    (stamp, i, _), n, image = camera.alternating_means(usable, count, 1, False)
    assert (i, n) == (2 * count, count)
    header = camera.LIVE_DISPLAY_HEADER.pack(stamp, i, 18, 35, count)
    assert camera.display_bytes(header, image) == header + expected.astype("<f4").tobytes()
    assert camera.display_bytes(header, image[:, :, ::-1]) == header + expected[:, :, ::-1].astype("<f4").tobytes()


def test_detector_history_does_not_broadcast_mismatched_images():
    with pytest.raises(ValueError):
        camera.mean_counts([np.zeros((3, 4), dtype="uint16"), np.zeros((1, 4), dtype="uint16")])


@pytest.mark.parametrize("paired", [True, False])
@pytest.mark.parametrize("reference", [None, (4, 80, 510, 180), (0, 184, 510, 180)])
def test_od_matches_full_frame_and_preserves_input(paired, reference, monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web/backend"))
    from vd2_paired_spectral import _fit_gain

    w, h = 629, 185
    rng = np.random.default_rng(57)
    data = rng.uniform(0, 900, (2, h, w)).astype("<f4")
    data[:, 67, 91] = np.nan
    header = camera.LIVE_DISPLAY_HEADER.pack(1, 2, w, h, 5)
    _, _, _, _, planes = unpack_display(header + data.tobytes(), 2, 5)
    noise = rng.uniform(0, 40, (w, h)).T
    if not paired:
        noise = np.ascontiguousarray(noise, dtype=np.float32)
    noise.setflags(write=False)
    absorption, base = planes - noise
    wavelengths = np.linspace(300., 760., w)
    if reference:
        start, stop, _, _ = reference
        design = np.polynomial.polynomial.polyvander(
            2 * (wavelengths - wavelengths.min()) / np.ptp(wavelengths) - 1, 3)
        base *= _fit_gain(design, absorption[start:stop].sum(axis=0), base[start:stop].sum(axis=0),
                          np.abs(wavelengths - 510) <= 90)
    valid = (absorption > 0) & (base > 0)
    expected = np.full((h, w), np.nan, dtype=np.float32)
    np.divide(base, absorption, out=expected, where=valid)
    np.log10(expected, out=expected, where=valid)
    expected *= 1000
    before = planes.tobytes(), noise.tobytes()
    actual = calculate_display_od(planes, noise, {"wavelengths": wavelengths}, reference)
    assert (planes.tobytes(), noise.tobytes()) == before
    assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("dtype", ["<u2", ">u2"])
def test_raw_detector_packet_preserves_unsigned_counts_and_owns_bytes(dtype):
    pixels = np.array([[0, 1, 257], [32767, 32768, 65535]], dtype=dtype)
    cases = (pixels, pixels.T, pixels[::-1, ::-1])
    packets = [camera.detector_bytes(b"prefix", view) for view in cases]
    expected = [b"prefix" + view.astype("<u2", copy=False).tobytes() for view in cases]
    pixels[:] = 0
    assert all(type(packet) is bytes for packet in packets)
    assert packets == expected
