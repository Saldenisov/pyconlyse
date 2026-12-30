"""Keep frame identity and selection independent of the H5 chunk layout."""

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")
from utilities.dataio import vd2_spectral_od as od
from utilities.dataio.vd2_camera_pairs import CameraFrames


def recording(path, *, depth=2, transpose=False, dtype="u2", embedded=True):
    rng = np.random.default_rng(42)
    raw = rng.integers(10, 3000, (14, 23, 37), dtype=np.uint16).astype(dtype)
    raw[:, 2, :4] = 0
    roles = np.array([0, 1, 1, 0, 1, 0, 1, 0, 0, 1, 1, 0, 0, 1])
    selected = ~np.isin(np.arange(len(raw)), [2, 5, 8, 9, 13])
    background = rng.uniform(0, 30, raw.shape[1:])
    with h5py.File(path, "w") as f:
        f["wavelengths"] = np.linspace(600, 400, raw.shape[1])
        f["timedelays"] = np.linspace(-1, 1, raw.shape[2])
        f.create_group("metadata").attrs["description"] = "run"
        if embedded:
            f["background"] = background
        f["beam_on"] = roles
        f["map_selection/included"] = selected
        f.create_dataset(
            "raw_data",
            data=raw.transpose(0, 2, 1) if transpose else raw,
            **({"chunks": (depth, 11, 9), "compression": "gzip"} if depth else {}),
        )
    return raw, roles, selected, background


def expected(raw, roles, selected, background, mode):
    if mode == "averaged":

        def mean(role):
            total = np.zeros_like(background)
            active = raw[(roles == role) & selected]
            for frame in active:
                total += frame
            return total / len(active) - background

        return od.log10_ratio(mean(0), mean(1))
    total, valid = np.zeros_like(background), np.zeros_like(background, dtype=int)
    for i in range(0, len(raw), 2):
        if selected[i] and selected[i + 1]:
            a, b = (i, i + 1) if roles[i] else (i + 1, i)
            result = od.log10_ratio(raw[b] - background, raw[a] - background)
            finite = np.isfinite(result)
            np.add(total, result, out=total, where=finite)
            valid += finite
    return np.divide(total, valid, out=np.full_like(total, np.nan), where=valid > 0)


def track(monkeypatch):
    reads, opens = [], []
    getitem = h5py.Dataset.__getitem__
    original = h5py.File

    def read(ds, index, *args, **kwargs):
        if ds.name == "/raw_data":
            reads.append(index)
        return getitem(ds, index, *args, **kwargs)

    def opened(path, *args, **kwargs):
        opens.append(Path(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", read)
    monkeypatch.setattr(h5py, "File", opened)
    return reads, opens


@pytest.mark.parametrize("transpose", [False, True])
@pytest.mark.parametrize("depth", [None, 1, 2, 3])
@pytest.mark.parametrize("mode", ["averaged", "individual"])
def test_chunk_reads_follow_active_camera_order(
    tmp_path, monkeypatch, transpose, depth, mode
):
    path = tmp_path / "camera.h5"
    raw, roles, selected, background = recording(path, depth=depth, transpose=transpose)
    reads, opens = track(monkeypatch)
    data, info = od.read_paired_od(path, mode)
    assert opens == [path]
    assert data.tobytes() == expected(raw, roles, selected, background, mode).tobytes()
    assert info.number_maps == len(raw)
    actual = []
    for index in reads:
        if isinstance(index, slice):
            assert index.stop - index.start == 2
            assert index.start // depth == (index.stop - 1) // depth
            actual.extend(range(index.start, index.stop))
        else:
            actual.append(index)
    wanted = (
        selected if mode == "averaged" else np.repeat(selected.reshape(-1, 2).all(1), 2)
    )
    assert actual == np.flatnonzero(wanted).tolist()
    if depth == 2:
        assert sum(isinstance(i, slice) for i in reads) == 3


def test_over_budget_pairs_stay_scalar(tmp_path, monkeypatch):
    path = tmp_path / "camera.h5"
    recording(path)
    monkeypatch.setattr(CameraFrames, "MAX_PAIR_BYTES", 1)
    reads, _ = track(monkeypatch)
    od.read_paired_od(path, "individual")
    assert reads == [0, 1, 6, 7, 10, 11]


@pytest.mark.parametrize("count", [1, 255, 256, 257, 65535, 65536])
def test_accumulator_precision_tracks_complete_pairs(count):
    from utilities.dataio.mean_pair_od import MeanPairOD

    acc = MeanPairOD((2, 4), pair_limit=count)
    assert np.iinfo(acc.counts.dtype).max >= count
    ones = np.ones((2, 4))
    # Start just below the final pair, including a pixel without valid light.
    acc.counts[:, :3] = count - 1
    acc.total[:, :3] = count - 1
    acc.seen = count - 1
    base = ones * 10
    base[:, 3] = 0
    acc.add(ones, base, None)
    with pytest.raises(ValueError, match="More camera pairs"):
        acc.add(ones, base, None)
    result = acc.finish()
    np.testing.assert_equal(result[:, :3], 1.0)
    assert np.isnan(result[:, 3]).all()


@pytest.mark.parametrize("dtype", ["f4", "f8", ">u2"])
def test_pair_strips_match_full_frames_with_bad_pixels(dtype):
    from utilities.dataio.mean_pair_od import MeanPairOD

    rng = np.random.default_rng(42)
    raw = rng.integers(10, 3000, (8, 150, 509), dtype="u2").astype(dtype)
    raw[:, 10, 10] = 0
    if raw.dtype.kind == "f":
        raw[1, 64, :3] = [np.nan, np.inf, -np.inf]
        raw[5, -1, 0] = 0
    raw = raw[:, :, ::-1]
    raw.setflags(write=False)
    dark = rng.uniform(0, 100, raw.shape[1:])
    roles = np.tile([0, 1], 4)
    reference = expected(raw, roles, np.ones(len(raw), bool), dark, "individual")
    acc = MeanPairOD(dark.shape, pair_limit=4)
    with np.errstate(all="raise"):
        for i in range(4):
            acc.add(raw[2 * i + 1], raw[2 * i], dark)
        result = acc.finish()
    assert result.tobytes() == reference.tobytes()


@pytest.fixture
def service(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "web/backend")
    )
    from treatment_service import TreatmentDataService

    return TreatmentDataService()


@pytest.mark.parametrize("include", [False, True])
@pytest.mark.parametrize("mode", ["averaged", "individual", *od.SPECTRAL_MODES])
def test_web_paired_opens_once_and_releases_source(
    tmp_path, service, monkeypatch, mode, include
):
    path = tmp_path / "camera.h5"
    recording(path, transpose=True)
    state = dict(
        paths={"ABS+BASE": str(path)},
        exp_type="HIS+NOISE",
        calc_mode=mode,
        include_excluded_maps=include,
    )
    with h5py.File(path) as h:
        opener = service._get_opener(path)
        info = opener.critical_info_from_handle(h, path)
        ids, read = od.h5_maps(opener, h, info, include)
        wanted = od.paired_od(h, ids, read, mode)
    with monkeypatch.context() as patch:
        _, opens = track(patch)
        data, info, source = service.calculate_od("paired", state)
    assert opens == [path] and source == path and data.tobytes() == wanted.tobytes()
    with h5py.File(path, "r+") as check:
        assert len(check["raw_data"]) == info.number_maps


@pytest.mark.parametrize("mode", ["averaged", *od.SPECTRAL_MODES])
def test_web_one_open_for_each_separate_input(tmp_path, service, monkeypatch, mode):
    paths = {}
    for role, level in (("ABS", 120), ("BASE", 230), ("NOISE", 3)):
        path = tmp_path / f"{role}.h5"
        recording(path, embedded=False, dtype="f4")
        with h5py.File(path, "a") as h:
            h["raw_data"][:] = np.float32(level)
        paths[role] = str(path)
    state = dict(
        paths=paths,
        exp_type="ABS+BASE+NOISE",
        calc_mode=mode,
        spectral_reference=dict(source=paths["ABS"], start=1, stop=5),
    )
    _, opens = track(monkeypatch)
    data, _, _ = service.calculate_od("separate", state)
    assert opens == [Path(p) for p in paths.values()]
    np.testing.assert_allclose(
        data, np.log10(227) - np.log10(117) if mode == "averaged" else 0, atol=1e-14
    )


def test_separate_averages_refuse_misaligned_h5_before_reading_any_frames(
    tmp_path, service, monkeypatch
):
    paths = {}
    for role in ("ABS", "BASE", "NOISE"):
        path = tmp_path / f"{role}.h5"
        recording(path, embedded=False)
        paths[role] = str(path)
    with h5py.File(paths["BASE"], "a") as h:
        h["wavelengths"][:] = h["wavelengths"][:][::-1]
    with monkeypatch.context() as patch:
        reads, opens = track(patch)
        with pytest.raises(ValueError, match="axes do not match"):
            service.calc_abs(
                "bad",
                dict(paths=paths, exp_type="ABS+BASE+NOISE", calc_mode="averaged"),
            )
        assert not reads
    assert not service.runtime_status("bad")["result_ready"]
    for path in opens:
        with h5py.File(path, "r+"):
            pass


@pytest.mark.parametrize("mode", ["averaged", *od.SPECTRAL_MODES])
def test_paired_external_bruit_reuses_the_signal_handle(
    tmp_path, service, monkeypatch, mode
):
    path = tmp_path / "signal.h5"
    raw, roles, selected, _ = recording(path, embedded=False)
    dark = tmp_path / "dark.h5"
    recording(dark, embedded=False)
    with h5py.File(dark, "a") as h:
        h["raw_data"][:] = 2
    state = dict(
        paths={"ABS+BASE": str(path), "NOISE": str(dark)},
        exp_type="HIS+NOISE",
        calc_mode=mode,
        spectral_reference=dict(source=str(path), start=1, stop=5),
    )
    _, opens = track(monkeypatch)
    data, _, _ = service.calculate_od("old", state)
    assert opens == [path, dark]
    if mode == "averaged":
        reference = expected(raw, roles, selected, np.full(raw.shape[1:], 2.0), mode)
        assert reference.tobytes() == data.tobytes()


def dark_file(path, level, *, status="completed", selected=None):
    with h5py.File(path, "w") as f:
        f.create_group("metadata").attrs["status"] = status
        f["wavelengths"] = np.linspace(600, 400, 4)
        f["timedelays"] = np.linspace(-1, 1, 3)
        f["raw_data"] = np.broadcast_to(
            np.array(level, dtype="u2").reshape(-1, 1, 1), (3, 4, 3)
        )
        if selected is not None:
            f["map_selection/included"] = np.array(selected, dtype=bool)


def his_state(service, tmp_path, monkeypatch):
    signal = tmp_path / "pair.his"
    signal.touch()
    original = service._get_opener_and_info

    def pairs(_):
        yield (
            SimpleNamespace(data=np.full((4, 3), 5.0)),
            SimpleNamespace(data=np.full((4, 3), 9.0)),
        )

    def reader(path):
        return (
            (SimpleNamespace(give_pair_maps=pairs), None)
            if path == signal
            else original(path)
        )

    monkeypatch.setattr(service, "_get_opener_and_info", reader)
    return {
        "paths": {"ABS+BASE": str(signal), "NOISE": str(tmp_path / "dark.h5")},
        "exp_type": "HIS+NOISE",
        "calc_mode": "individual",
    }


def test_his_bruit_same_name_replacement_and_session_reset(
    service, tmp_path, monkeypatch
):
    state = his_state(service, tmp_path, monkeypatch)
    path, other = tmp_path / "dark.h5", tmp_path / "other.h5"
    dark_file(path, 1)
    dark_file(other, 3)
    stat = path.stat()
    os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert other.stat().st_size == stat.st_size
    assert other.stat().st_mtime_ns == stat.st_mtime_ns
    _, opens = track(monkeypatch)
    assert service.average_noise("a", state)["noise_ready"]
    for mode in ("averaged", "individual"):
        state["calc_mode"] = mode
        np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(2))
    assert opens == [path]
    other.replace(path)
    np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(3))
    service.reset_runtime("a")
    assert not service.runtime_status("a")["noise_ready"]
    np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(3))
    assert opens == [path] * 3


def test_his_bruit_selection_change_and_active_file(service, tmp_path, monkeypatch):
    state = his_state(service, tmp_path, monkeypatch)
    dark, active = tmp_path / "dark.h5", tmp_path / "recording.h5"
    dark_file(dark, [1, 1, 4], selected=[True, True, False])
    dark_file(active, 3, status="recording")
    _, opens = track(monkeypatch)
    np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(2))
    state["include_excluded_maps"] = True
    np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(7 / 3))
    state["paths"]["NOISE"] = str(active)
    for _ in range(2):
        np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(3))
    assert opens == [dark, dark, active, active]


@pytest.mark.parametrize("interrupt", ["reset", "change"])
def test_his_bruit_interrupted_load_is_not_published(
    service, tmp_path, monkeypatch, interrupt
):
    from treatment_od_inputs import DetectorSource

    state = his_state(service, tmp_path, monkeypatch)
    path = tmp_path / "dark.h5"
    dark_file(path, 1)
    original = DetectorSource.average

    def interrupted(source, include):
        result = original(source, include)
        if interrupt == "reset":
            service.reset_runtime("a")
        else:
            stat = path.stat()
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))
        return result

    _, opens = track(monkeypatch)
    with monkeypatch.context() as ctx:
        ctx.setattr(DetectorSource, "average", interrupted)
        with pytest.raises(
            ValueError, match="reset while averaging|changed while averaging"
        ):
            service.calculate_od("a", state)
    assert not service.runtime_status("a")["noise_ready"]
    np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(2))
    assert opens == [path, path]


def test_his_bruit_external_pixels_not_pinned_by_parent_revision(
    service, tmp_path, monkeypatch
):
    state = his_state(service, tmp_path, monkeypatch)
    path, raw = tmp_path / "dark.h5", tmp_path / "raw.h5"
    dark_file(raw, 1)
    dark_file(path, 0)
    with h5py.File(path, "r+") as f:
        del f["raw_data"]
        f["raw_data"] = h5py.ExternalLink(raw.name, "raw_data")
    np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(2))
    dark_file(raw, 3)
    np.testing.assert_allclose(service.calculate_od("a", state)[0], np.log10(3))


@pytest.mark.parametrize("shape", [(1, 37), (23, 1), (37, 1), (1, 23), (2, 37)])
def test_bad_axes_cannot_broadcast_across_missing_detector_pixels(
    service, tmp_path, monkeypatch, shape
):
    path = tmp_path / "short.h5"
    recording(path)
    with h5py.File(path, "r+") as h:
        del h["raw_data"]
        h["raw_data"] = np.ones((14, *shape), dtype="u2")
    reads, _ = track(monkeypatch)
    with pytest.raises(ValueError, match="does not match axes"):
        od.read_paired_od(path, "averaged")
    with pytest.raises(ValueError, match="does not match axes"):
        service.average_noise("short", {"paths": {"NOISE": str(path)}})
    assert not reads
    assert not service.runtime_status("short")["noise_ready"]
