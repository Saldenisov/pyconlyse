"""VD2 pair calculations and frame ownership without devices or network I/O."""

import base64
import importlib
import struct
import threading
import weakref
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest


@pytest.fixture
def paired(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "web/backend")
    )
    return importlib.import_module("vd2_paired_acquisition")


@pytest.fixture
def dark_file(paired, tmp_path, monkeypatch):
    storage = importlib.import_module("vd2_paired_storage")
    path = tmp_path / "bruit.h5"
    artifact = {"id": "test"}

    def select(root, sample, reuse, *, compatible):
        assert compatible(artifact)
        return artifact

    monkeypatch.setattr(storage, "select_dark_artifact", select)
    monkeypatch.setattr(storage, "artifact_file", lambda *_: path)

    def make(n):
        data = np.random.default_rng(42).uniform(2, 200, (n, 19, 13))
        with h5py.File(path, "w") as handle:
            handle["raw_data"] = data
            handle["wavelengths"] = np.linspace(300, 700, 19)
            handle["timedelays"] = np.arange(13)
            handle.create_group("metadata")
        return data

    return make


def _request(paired, *, spectral=True, precision=True, band=True):
    return SimpleNamespace(
        mode="precision" if precision else "fixed",
        method=paired.SPECTRAL_METHOD if spectral else "mean_pair_od",
        band=object() if band else None,
        roi=None,
        sample_name="test",
        reuse_bruit="latest",
    )


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("precision", [True, False])
@pytest.mark.parametrize("spectral", [True, False])
def test_dark_block_retention_is_independent_of_reduction_order(
    paired, dark_file, tmp_path, direct, precision, spectral
):
    data = dark_file(37)
    run = paired.PairedAcquisition()
    request = _request(paired, spectral=spectral, precision=precision)
    dark = run._load_dark(tmp_path, request, bool, direct=direct)
    n = 16 if precision or not direct else 1
    expected = np.zeros(data.shape[1:])
    blocks = []
    for i in range(n):
        start = i * (len(data) // n)
        end = (i + 1) * (len(data) // n) if i + 1 < n else len(data)
        part = np.zeros_like(expected)
        for offset in range(start, end, 4):
            part += data[offset : min(end, offset + 4)].sum(axis=0)
        expected += part
        if n > 1 and not spectral:
            blocks.append(part / (end - start))
    assert dark.image.tobytes() == (expected / len(data)).tobytes()
    assert len(dark.roi_blocks) == len(blocks)
    for saved, reference in zip(dark.roi_blocks, blocks):
        assert saved.tobytes() == reference.tobytes()
        assert not np.shares_memory(saved, dark.image)


def test_precision_roi_keeps_only_subregions(paired, dark_file, tmp_path):
    detector = importlib.import_module("vd2_paired_analysis")
    data = dark_file(8)
    request = _request(paired, spectral=False, band=False)
    request.roi = detector.DetectorROI(2, 11, 3, 5, 19, 13)
    run = paired.PairedAcquisition()
    dark = run._load_dark(tmp_path, request, bool, direct=True)
    assert len(dark.roi_blocks) == 4
    for i, block in enumerate(dark.roi_blocks):
        expected = data[2 * i : 2 * i + 2].mean(0)[request.roi.slices]
        np.testing.assert_array_equal(block, expected)
        assert block.flags.owndata


def test_spectral_dark_still_rejects_short_invalid_or_cancelled_input(
    paired, dark_file, tmp_path
):
    run = paired.PairedAcquisition()
    dark_file(7)
    with pytest.raises(ValueError, match="eight"):
        run._load_dark(tmp_path, _request(paired), bool, direct=True)
    with pytest.raises(ValueError, match="eight"):
        run._load_dark(tmp_path, _request(paired, precision=False), bool, direct=False)
    dark_file(8)
    with h5py.File(tmp_path / "bruit.h5", "r+") as handle:
        handle["raw_data"][4, 3, 2] = np.nan
    with pytest.raises(ValueError, match="invalid detector"):
        run._load_dark(tmp_path, _request(paired), bool, direct=True)
    run._stop.set()
    assert run._load_dark(tmp_path, _request(paired), bool, direct=True) is None


def _full_od(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where((a > 0) & (b > 0), 1000 * np.log10(b / a), np.nan)


def _full_traces(sums):
    a, b = sums
    return _full_od(a.sum(0), b.sum(0)), _full_od(a, b).mean(1)


@pytest.mark.parametrize("irregular", [True, False])
@pytest.mark.parametrize("limit", ["all", "single_row", "single_column"])
def test_spectral_blocks_and_trace_order(paired, monkeypatch, irregular, limit):
    spectral = importlib.import_module("vd2_paired_spectral")
    kinetics = importlib.import_module("vd2_paired_kinetics")
    detector = importlib.import_module("vd2_paired_analysis")
    rng = np.random.default_rng(42)
    shape = 55, 37
    dark = rng.uniform(1, 10, shape)
    wave = np.linspace(700, 300, shape[0])
    times = np.arange(shape[1], dtype=float)
    if irregular:
        rng.shuffle(times[5:])
    x1, y1 = shape[0] - 3, shape[1] - 1
    if limit == "single_row":
        y1 = 7
        times[7] = 15
    if limit == "single_column":
        x1 = 5
    roi = detector.DetectorROI(5, x1, 7, y1, *shape)
    model = paired.SpectralPairAnalysis(
        dark,
        wave,
        times,
        kinetics.SpectralBand(500, 140, 5),
        delay_range=(6, 32),
        calibrated_columns=(2, shape[0] - 3),
        precision_axis="both",
        roi=roi,
    )
    gain = rng.uniform(0.9, 1.1, len(wave) - 4)
    monkeypatch.setattr(spectral, "_fit_gain", lambda *_: gain)
    total = np.zeros_like(model._total)
    block = np.zeros_like(model._block)
    bounds = np.ix_(model.columns, model.rows)
    previous = None
    short, long = [], []
    for i in range(1, 182):
        a, b = rng.integers(30, 60000, (2, *shape[::-1]), dtype="uint16")
        a, b = a.T, b.T
        a.setflags(write=False)
        b.setflags(write=False)
        for role, plane in enumerate((a - dark, b - dark)):
            part = plane[model.calibrated]
            if role:
                part *= gain[:, None]
            total[role] += part
            block[role] += part[bounds]
        assert model.add(a, b) == (i % 20 == 0)
        if i % 20 == 0:
            short.append(_full_traces(block))
            if previous is None:
                previous = block.copy()
            else:
                long.append(_full_traces(previous + block))
                previous = None
            block.fill(0)
        if i not in (1, 20, 40, 159, 160, 180, 181):
            continue
        model.calculate()
        expected = _full_traces(total[:, model.columns][:, :, model.rows])
        assert model.values.tobytes() == expected[0].tobytes()
        assert model.spectrum.tobytes() == expected[1].tobytes()
        expected_map = np.full(shape, np.nan)
        expected_map[model.calibrated] = _full_od(*total) / 1000
        assert model.corrected_map().tobytes() == expected_map.tobytes()
        assert model._total.tobytes() == total.tobytes()
        if i < 160:
            assert model.error_mod is None
            continue
        errors = []
        for axis in (0, 1):
            estimates = [
                np.std([pair[axis] for pair in series], axis=0, ddof=1)
                / np.sqrt(len(series))
                for series in (short, long)
            ]
            errors.append(np.maximum(*estimates))
        assert model.errors.tobytes() == errors[0].tobytes()
        assert model.spectrum_errors.tobytes() == errors[1].tobytes()
        assert model.error_mod == max(errors[0].max(), errors[1].max())


def test_bad_pair_cannot_broadcast_or_partially_update_spectral_totals(paired):
    kinetics = importlib.import_module("vd2_paired_kinetics")
    shape = 9, 7
    model = paired.SpectralPairAnalysis(
        np.ones(shape),
        np.linspace(300, 700, 9),
        np.arange(7),
        kinetics.SpectralBand(500, 150, 2),
    )
    valid = np.full(shape, 200, dtype=np.uint16)
    for invalid in (valid[:1], valid[:, :1], valid[:, :-1], valid.T):
        with pytest.raises(ValueError, match="dimensions"):
            model.add(valid, invalid)
        assert not model._total.any() and not model._block.any()
        assert model.pairs_used == 0
    base = valid.copy()
    base[3, 5] = 0
    model.add(valid, base)
    model.calculate()
    assert np.isnan(model.corrected_map()[3, 5])
    assert np.isnan(model.spectrum[2])


@pytest.mark.parametrize("dtype", ["uint8", "uint16", ">u2", "uint32"])
@pytest.mark.parametrize("layout", ["C", "T", "strided", "flat", "small"])
def test_preview_preserves_percentiles_orientation_and_raw_counts(
    paired, dtype, layout
):
    rng = np.random.default_rng(42)
    maximum = np.iinfo(dtype).max
    pixels = rng.integers(0, maximum, size=(573, 339), dtype=np.uint32).astype(dtype)
    pixels[0, 0], pixels[-1, -1] = 0, maximum
    if layout == "T":
        pixels = pixels.T
    if layout == "strided":
        pixels = pixels[::-2, ::-1]
    if layout == "flat":
        pixels.fill(maximum)
    if layout == "small":
        pixels = pixels[:7, :11]
    pixels.setflags(write=False)
    before = pixels.tobytes()
    low, high = np.percentile(pixels, (1, 99))
    expected = np.clip(
        (pixels.T.astype(np.float32) - low) * (255 / max(1, high - low)), 0, 255
    ).astype("u1")
    result = paired._preview(pixels, 123)
    assert result["frame_sequence"] == 123
    assert (result["width"], result["height"]) == pixels.shape
    assert base64.b64decode(result["pixels_b64"]) == expected.tobytes()
    assert pixels.tobytes() == before


class _Recording:
    frame_count = 0
    committed = 0

    def append(self, image, sequence, timestamp, role):
        self.frame_count += 1

    def commit_pair(self):
        self.committed += 1


def _fixed_request(**options):
    settings = dict(
        pair_limit=3,
        guided=False,
        target_mod=None,
        mode="fixed",
        first_map_with_electrons=True,
        method="mean_pair_od",
    )
    return SimpleNamespace(**dict(settings, **options))


def test_paired_read_only_keeps_the_unmatched_frame_between_reads(paired):
    refs = []
    seen = []

    def read(_):
        seen.append([i for i, ref in enumerate(refs) if ref() is not None])
        sequence = len(refs)
        image = np.full((2, 3), sequence + 1, dtype="uint16")
        refs.append(weakref.ref(image))
        return image, sequence, 100.0 * sequence

    run = paired.PairedAcquisition()
    recording = _Recording()
    analysis = paired.PairedAnalysis(np.zeros((2, 3)), None)
    reason = run._read_pairs(
        None, _fixed_request(), recording, analysis, read_frame=read, skip_frames=2
    )
    assert reason == "pair_count_reached"
    assert recording.committed == run.status()["pairs_recorded"] == 3
    assert seen == [[], [], [], [2], [], [4], [], [6]]
    assert not any(ref() is not None for ref in refs)


def test_suspended_dcam_iterator_does_not_pin_a_consumed_packet(paired):
    direct = importlib.import_module("vd2_direct_recording")

    class Packet(bytearray):
        pass

    refs = []

    def read():
        raw = Packet(struct.pack("<qqHH", 100, 1, 200, 201))
        refs.append(weakref.ref(raw))
        return "vd2-frame-v1", raw

    ccd = SimpleNamespace(ReadSequenceFrame=read)
    frames = direct._sequence_frames(ccd, (None, ([1, 2],), [0]))
    _, _, pixels = next(frames)
    assert pixels.tolist() == [[200, 201]]
    assert refs[0]() is not None
    del pixels
    assert refs[0]() is None
    frames.close()


@pytest.mark.parametrize("failure", ["commit", "kinetics", "calculate"])
def test_pair_count_tracks_h5_checkpoint_even_if_profile_fails(paired, failure):
    run = paired.PairedAcquisition()
    run._update(pairs_recorded=0)
    recording = _Recording()
    analysis = paired.PairedAnalysis(np.zeros((2, 3)), None)

    def fail(*args):
        raise RuntimeError("injected")

    if failure == "commit":
        recording.commit_pair = fail
    kinetics = SimpleNamespace(
        add=fail if failure == "kinetics" else lambda *args: True, calculate=fail
    )
    frames = iter((np.ones((2, 3)), i, i * 100.0) for i in range(2))
    with pytest.raises(RuntimeError, match="injected"):
        run._read_pairs(
            None,
            _fixed_request(),
            recording,
            analysis,
            kinetics,
            read_frame=lambda _: next(frames),
        )
    assert run.status()["pairs_recorded"] == recording.committed
    assert recording.committed == int(failure != "commit")


@pytest.mark.parametrize("failure", ["construct", "start"])
def test_paired_worker_failure_releases_camera_and_allows_retry(
    paired, monkeypatch, tmp_path, failure
):
    audit = importlib.import_module("audit_log")
    monkeypatch.setattr(audit, "capture_background_activity", lambda: lambda *_: None)
    run = paired.PairedAcquisition()
    request = paired.PairedRequest(
        str(tmp_path), "test", "latest", "fixed", True, 1, None, "external_rising", None
    )

    def fail():
        raise RuntimeError("thread unavailable")

    def factory(**kwargs):
        if failure == "construct":
            fail()
        return SimpleNamespace(start=fail)

    with monkeypatch.context() as patch:
        patch.setattr(
            paired, "threading", SimpleNamespace(Thread=factory, Event=threading.Event)
        )
        with pytest.raises(RuntimeError, match="thread unavailable"):
            run.start(None, request)
    failed = run.status()
    assert failed["active"] is False
    assert failed["status"] == "failed"
    assert failed["stop_reason"] == "fault"
    assert failed["error"] == "thread unavailable"
    assert run._thread is None and run._audit is None
    run.wait(0)

    def finish(*args):
        run._update(status="stopped", active=False)

    monkeypatch.setattr(run, "_run", finish)
    retry = run.start(None, request)
    run.wait(3)
    assert retry["job_id"] != failed["job_id"]
    assert run.status()["status"] == "stopped"
