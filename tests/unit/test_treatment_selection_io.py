"""I/O, freshness and ownership of Data Treatment selection previews."""

import os
import sys
import weakref
from pathlib import Path

import numpy as np
import pytest

BACKEND = Path(__file__).resolve().parents[2] / "web/backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_service import TreatmentDataService
from utilities.dataio import ASCIIOpener


def _dat(path, offset=0, transpose=False):
    data = np.arange(12.0).reshape(4, 3) + offset
    table = np.zeros((5, 4))
    table[1:, 0] = [680, 620, 520, 390]
    table[0, 1:] = [-2, 0, 1]
    table[1:, 1:] = data
    np.savetxt(path, table.T if transpose else table, fmt="%08.2f")
    return data


@pytest.fixture
def tables(monkeypatch):
    references = []
    load = np.loadtxt

    def track(*args, **kwargs):
        table = load(*args, **kwargs)
        references.append(weakref.ref(table))
        return table

    monkeypatch.setattr(np, "loadtxt", track)
    return references


@pytest.mark.parametrize("transpose", [True, False])
def test_one_dat_read_for_metadata_and_independent_maps(tmp_path, tables, transpose):
    path = tmp_path / "signal.dat"
    data = _dat(path, transpose=transpose)
    opener = ASCIIOpener()
    info = opener.read_critical_info(path)
    measurement, _ = opener.read_map(path)
    measurement.data[0, 0] = -1
    measurement.wavelengths[0] = 900
    fresh, _ = opener.read_map(path, 0)
    assert len(tables) == 1
    np.testing.assert_equal(fresh.data, data)
    assert fresh.wavelengths[0] == info.wavelengths[0] == 680
    assert info.timedelays.base is None and info.wavelengths.base is None


def test_replacing_same_dat_invalidates_data_and_axes(tmp_path):
    path = tmp_path / "input.dat"
    _dat(path)
    opener = ASCIIOpener()
    opener.read_map(path)
    previous = path.stat()
    new = tmp_path / "other.dat"
    new_data = _dat(new, 40)
    new.write_bytes(new.read_bytes().replace(b"00680.00", b"00730.00"))
    os.utime(new, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert new.stat().st_size == previous.st_size
    new.replace(path)
    fresh, _ = opener.read_map(path)
    np.testing.assert_equal(fresh.data, new_data)
    assert fresh.wavelengths[0] == 730
    assert opener.paths[path].wavelengths[0] == 730


def test_dat_metadata_does_not_pin_old_tables(tmp_path, tables):
    opener = ASCIIOpener()
    for i in range(10):
        path = tmp_path / f"{i}.dat"
        _dat(path, i)
        opener.read_map(path)
    assert sum(ref() is not None for ref in tables) <= 1
    assert len(opener.paths) == 10
    instance = weakref.ref(opener)
    del opener
    assert instance() is None
    assert not any(ref() is not None for ref in tables)


def test_dat_preview_validation_and_selections_share_one_parse(tmp_path, tables):
    path = tmp_path / "signal.dat"
    _dat(path)
    service = TreatmentDataService()
    service.validate_dat_preview(path)
    for i in range(3):
        result = service.get_selection_view(
            {
                "active_data_type": "DAT",
                "dat_preview_path": str(path),
                "selection": {"x1": i, "x2": i + 1},
            },
            session_id="s",
        )
        assert result["kinetics"]["y"] == [3 * i, 3 * i + 1, 3 * i + 2]
    assert len(tables) == 1


def test_strict_preview_cannot_inherit_legacy_header_or_invalid_axis(tmp_path):
    path = tmp_path / "signal.dat"
    _dat(path)
    service = TreatmentDataService()
    path.write_bytes(b"old header\n" + path.read_bytes())
    legacy, _ = service._get_opener(path).read_map(path)
    assert legacy.data.shape == (4, 3)
    with pytest.raises(ValueError, match="Could not parse OD DAT"):
        service.validate_dat_preview(path)
    _dat(path)
    path.write_bytes(path.read_bytes().replace(b"00620.00", b"00900.00"))
    with pytest.raises(ValueError, match="monotonic"):
        service.validate_dat_preview(path)


def test_dat_over_budget_is_not_retained(tmp_path, tables):
    path = tmp_path / "signal.dat"
    _dat(path)
    opener = ASCIIOpener()
    opener._max_table_bytes = 8
    for _ in range(2):
        measurement, _ = opener.read_map(path)
        assert measurement.data.shape == (4, 3)
    assert len(tables) == 2
    assert not any(ref() is not None for ref in tables)


def _h5(path, *, status="completed", offset=0, roles=True, reverse=False):
    h5py = pytest.importorskip("h5py")
    data = np.arange(60, dtype=np.uint16).reshape(5, 4, 3) + offset
    with h5py.File(path, "w") as handle:
        metadata = handle.create_group("metadata")
        metadata.attrs.update(status=status, time_scale="us")
        handle["raw_data"] = data.transpose(0, 2, 1) if reverse else data
        handle["wavelengths"] = [680, 620, 520, 390]
        handle["timedelays"] = [-2, 0, 1]
        if roles:
            handle["beam_on"] = [0, 1, 0, 1, 0]
    return {"paths": {"ABS+BASE": str(path)}, "active_data_type": "ABS+BASE"}


@pytest.fixture
def frames(monkeypatch):
    h5py = pytest.importorskip("h5py")
    calls = []
    read = h5py.Dataset.__getitem__

    def observe(dataset, index, *args, **kwargs):
        result = read(dataset, index, *args, **kwargs)
        if dataset.name == "/raw_data":
            calls.append(int(index))
        return result

    monkeypatch.setattr(h5py.Dataset, "__getitem__", observe)
    return calls


@pytest.mark.parametrize("reverse", [True, False])
def test_cursor_changes_reuse_only_the_current_frame(tmp_path, frames, reverse):
    path = tmp_path / "frames.h5"
    state = _h5(path, reverse=reverse)
    service = TreatmentDataService()
    for x in range(3):
        state["selection"] = {"x1": x, "x2": x + 1}
        view = service.get_selection_view(state, "s")
        assert view["kinetics"]["y"] == [x * 3, x * 3 + 1, x * 3 + 2]
        assert view["spectral_reference_source"] is None
    assert frames == [0]
    state["map_index"] = 1
    view = service.get_selection_view(state, "s")
    assert view["spectral_reference_source"] == str(path)
    assert view["kinetics"]["y"] == [18, 19, 20]
    service.get_selection_view(state, "other")
    service.get_selection_view(state, "s")
    service.reset_runtime("s")
    service.get_selection_view(state, "s")
    assert frames == [0, 1, 1, 1]


def test_changing_first_frame_preserves_role_logic_and_replacement_refreshes(tmp_path):
    path = tmp_path / "frames.h5"
    state = _h5(path, roles=False)
    service = TreatmentDataService()
    assert service.get_selection_view(state, "s")["spectral_reference_source"] == str(
        path
    )
    state["first_map_with_electrons"] = False
    before = service.get_selection_view(state, "s")
    assert before["spectral_reference_source"] is None
    other = tmp_path / "new.h5"
    _h5(other, roles=False, offset=120)
    other.replace(path)
    after = service.get_selection_view(state, "s")
    assert after["kinetics"]["y"][0] == before["kinetics"]["y"][0] + 120
    state["map_index"] = 5
    with pytest.raises(ValueError, match="outside"):
        service.get_selection_view(state, "s")


def test_growing_h5_and_external_phase_table_are_not_retained(tmp_path, frames):
    h5py = pytest.importorskip("h5py")
    state = _h5(tmp_path / "active.h5", status="recording")
    service = TreatmentDataService()
    for _ in range(2):
        service.get_selection_view(state, "s")
    link = tmp_path / "link.h5"
    state = _h5(link, roles=False)
    with h5py.File(link, "a") as source:
        source["beam_on"] = h5py.ExternalLink("active.h5", "/beam_on")
    assert service.get_selection_view(state, "s")["spectral_reference_source"] is None
    with h5py.File(tmp_path / "active.h5", "a") as source:
        source["beam_on"][0] = 1
    assert service.get_selection_view(state, "s")["spectral_reference_source"] == str(
        link
    )
    assert frames == [0, 0, 0, 0]


def test_one_file_open_for_paired_frame_and_axes(tmp_path, monkeypatch):
    h5py = pytest.importorskip("h5py")
    path = tmp_path / "capture.h5"
    state = _h5(path)
    service = TreatmentDataService()
    original = h5py.File
    opens = []

    def observe(*args, **kwargs):
        handle = original(*args, **kwargs)
        opens.append(handle)
        return handle

    monkeypatch.setattr(h5py, "File", observe)
    for i in range(3):
        state["selection"] = {"x1": i, "x2": i + 1}
        service.get_selection_view(state, "s")
    assert len(opens) == 1
    assert not opens[0].id.valid


def test_failed_revision_check_cannot_populate_frame_cache(
    tmp_path, monkeypatch, frames
):
    import treatment_selection_frames as module

    path = tmp_path / "capture.h5"
    state = _h5(path)
    service = TreatmentDataService()
    true_revision = module._file_revision(path)
    revisions = iter((true_revision, ("replaced",)))
    with monkeypatch.context() as patch:
        patch.setattr(module, "_file_revision", lambda path: next(revisions))
        with pytest.raises(ValueError, match="source changed"):
            service.get_selection_view(state, "s")
    service.get_selection_view(state, "s")
    assert frames == [0, 0]


def test_preview_dat_is_read_only_and_isolated_from_desktop_edits(tmp_path):
    path = tmp_path / "data.dat"
    original = _dat(path)
    opener = ASCIIOpener()
    info, frame = opener.preview_map(path)
    assert not frame.flags.writeable
    info.timedelays[0] = 100
    editable, _ = opener.read_map(path)
    editable.data[0, 0] = 105
    np.testing.assert_equal(frame, original)
    assert editable.timedelays[0] == -2


@pytest.mark.parametrize("reverse", [True, False])
def test_file_info_gets_layout_and_legacy_count_without_pixels(
    tmp_path, frames, reverse
):
    h5py = pytest.importorskip("h5py")
    path = tmp_path / "capture.h5"
    _h5(path, reverse=reverse)
    with h5py.File(path, "a") as source:
        source["metadata"].attrs["original_measurements"] = 9
    info = TreatmentDataService().get_file_info(path)
    assert info["data_shape"] == [4, 3]
    assert info["number_maps"] == 5
    assert info["original_number_maps"] == 9
    assert info["time_scale"] == "us"
    assert frames == []


def test_file_info_rejects_empty_h5(tmp_path):
    h5py = pytest.importorskip("h5py")
    path = tmp_path / "empty.h5"
    _h5(path)
    with h5py.File(path, "a") as source:
        del source["raw_data"]
        source.create_dataset("raw_data", shape=(0, 4, 3))
    with pytest.raises(ValueError, match="first map"):
        TreatmentDataService().get_file_info(path)


def test_remote_summary_uses_seekable_metadata_only(tmp_path, frames):
    import io
    from unittest.mock import Mock

    import treatment_api_file_routes

    h5py = pytest.importorskip("h5py")
    path = tmp_path / "capture.h5"
    with h5py.File(path, "w") as handle:
        handle["raw_data"] = np.ones((8, 512, 256), dtype=np.uint16)
        handle["wavelengths"] = np.linspace(780, 300, 512)
        handle["timedelays"] = np.linspace(-2, 4, 256)
        handle.create_group("metadata").attrs["time_scale"] = "us"

    class Remote(io.BytesIO):
        received = 0

        def readinto(self, buffer):
            count = super().readinto(buffer)
            self.received += count
            return count

        def read(self, size=-1):
            data = super().read(size)
            self.received += len(data)
            return data

    stream = Remote(path.read_bytes())
    remote = "smb://test/data/capture.h5"
    api = Mock(Path=Path)
    api.request.args = {"file_path": remote}
    api._current_session_id.return_value = "s"
    api._ensure_within_allowed_root.return_value = remote
    api._path_suffix.return_value = ".h5"
    api.is_smb_path.return_value = True
    api._mapped_smb_local_file.return_value = None
    api.smb_isfile.return_value = True
    api.open_smb_treatment_file.return_value = stream
    api._cache_assignable_source.side_effect = AssertionError("copied whole H5")
    api.treatment_service = TreatmentDataService()
    api._json_response.side_effect = lambda payload, session: payload
    treatment_api_file_routes.bind(api)
    summary = api.get_file_summary()["file_summary"]
    api._ensure_within_allowed_root.assert_called_once_with(remote)
    assert summary["number_maps"] == 8
    assert summary["wavelength_max"] == 780
    assert summary["file_path"] == remote
    assert stream.closed and 0 < stream.received < path.stat().st_size // 10
    assert not frames


@pytest.mark.parametrize("transpose", [True, False])
@pytest.mark.parametrize("kind", ["uint", "float", "missing", "all_missing", "empty"])
def test_preview_preserves_statistics_and_nonfinite_gaps(kind, transpose):
    data = np.linspace(-10, 5, 121).reshape(11, 11)
    if kind == "uint":
        data = (data + 10).astype(np.uint16)
    elif kind == "missing":
        data[4, :3] = [np.nan, np.inf, -np.inf]
    elif kind == "all_missing":
        data.fill(np.nan)
    elif kind == "empty":
        data = data[:0]
    if transpose:
        data = data.T
    valid = np.isfinite(data)
    expected = data[valid]
    assert (
        TreatmentDataService._finite_list(data) == np.where(valid, data, None).tolist()
    )
    assert TreatmentDataService._finite_statistics(data) == {
        "min": float(expected.min()) if expected.size else None,
        "max": float(expected.max()) if expected.size else None,
        "mean": float(expected.mean()) if expected.size else None,
        "valid_pixels": int(expected.size),
        "invalid_pixels": int(data.size - expected.size),
    }


@pytest.mark.parametrize("axis", [0, 1])
@pytest.mark.parametrize("descending", [True, False])
def test_export_range_means_use_original_detector_order(axis, descending):
    from treatment_selection_averages import average_table

    variables = np.array([390.0, 520.0, 535.0, 620.0, 680.0])
    if descending:
        variables = variables[::-1]
    x = np.arange(37, dtype=float)
    raw = np.random.default_rng(42).normal(size=(variables.size, x.size))
    data = raw.T if axis else raw
    requests = [(520, 15), (570, 12), (680, 0), (390, 0), (540, 100)]
    result, windows = average_table(data, variables, x, axis, requests)
    assert [w["center"] for w in windows] == [520, 680, 390, 540]
    expected = []
    for center, width in requests:
        matches = np.flatnonzero(np.abs(variables - center) <= width)
        if not len(matches):
            continue
        lo, hi = int(matches[0]), int(matches[-1]) + 1
        entry = windows[len(expected) // 2]
        assert (lo, hi) == (entry["lower_index"], entry["upper_index"])
        values = data[:, lo:hi] if axis else data[lo:hi, :]
        expected.extend(
            [
                np.r_[abs(variables[lo] - variables[hi - 1]) / 2, x],
                np.r_[center, np.mean(values, axis=axis)],
            ]
        )
    assert np.asarray(expected).T.tobytes() == result.tobytes()


def test_export_kinetics_skips_empty_intervals_in_descending_dat(tmp_path):
    path = tmp_path / "input.dat"
    data = _dat(path)
    service = TreatmentDataService()
    state = {"active_data_type": "DAT", "dat_preview_path": str(path)}
    saved = service.export_selection_average(state, "kinetics", "570 12; 620 0; 520 0")
    assert [r["lower_index"] for r in saved["ranges"]] == [1, 2]
    table = np.loadtxt(saved["output_path"])
    np.testing.assert_equal(table[1:, 1::2], data[1:3].T)
    with pytest.raises(ValueError, match="None of the requested"):
        service.export_selection_average(state, "kinetics", "570 12")


@pytest.mark.parametrize(
    "variables", [[1, np.nan, 3], [1, 3, 2], [4, 2, 3], [[2], [3]]]
)
def test_selection_rejects_ambiguous_axes(variables):
    with pytest.raises(ValueError, match="axis"):
        TreatmentDataService._resolve_average_range_bounds(variables, 2, 0.2)


def test_selection_exports_reuse_preview_and_refresh_replaced_frame(tmp_path, frames):
    path = tmp_path / "input.h5"
    state = _h5(path, reverse=True)
    service = TreatmentDataService()
    service.get_selection_view(state, "s")
    kinetics = service.export_selection_average(
        state, "kinetics", "620 0", session_id="s"
    )
    spectra = service.export_selection_average(state, "spectra", "0 0", session_id="s")
    assert frames == [0]
    np.testing.assert_equal(np.loadtxt(kinetics["output_path"])[1:, 1], [3, 4, 5])
    np.testing.assert_equal(np.loadtxt(spectra["output_path"])[1:, 1], [1, 4, 7, 10])
    newer = tmp_path / "next.h5"
    _h5(newer, offset=100)
    newer.replace(path)
    service.export_selection_average(state, "kinetics", "620 0", session_id="s")
    assert frames == [0, 0]
    np.testing.assert_equal(np.loadtxt(kinetics["output_path"])[1:, 1], [103, 104, 105])


def test_export_uses_selected_od_without_opening_raw_or_another_session(
    tmp_path, frames
):
    path = tmp_path / "sample.h5"
    state = _h5(path)
    state.update(active_data_type="OD", map_index=2)
    service = TreatmentDataService()
    info = service._get_opener_and_info(path)[1]
    result = np.arange(12, dtype=float).reshape(4, 3) / 1000
    service._store_od_result("od", result, info, path)
    preview = service.get_selection_view(state, "od")
    assert preview["active_data_type"] == "OD"
    response = service.export_selection_average(
        state, "kinetics", "620 0", session_id="od"
    )
    assert response["active_data_type"] == "OD" and response["map_index"] == 0
    np.testing.assert_equal(np.loadtxt(response["output_path"])[1:, 1], result[1])
    with pytest.raises(ValueError, match="No calculated OD"):
        service.export_selection_average(state, "kinetics", "620 0", session_id="other")
    assert frames == []


@pytest.mark.parametrize("stage", ["format", "flush", "replace"])
def test_failed_range_export_retains_previous_text_file(tmp_path, monkeypatch, stage):
    import treatment_selection as selection

    path = tmp_path / "input.dat"
    _dat(path)
    target = tmp_path / "input_spectra.txt"
    target.write_bytes(b"previous")
    state = {"active_data_type": "DAT", "dat_preview_path": str(path)}

    def fail(*args, **kwargs):
        if stage == "format":
            args[0].write("partial")
        raise OSError("test failure")

    if stage == "format":
        monkeypatch.setattr(selection.np, "savetxt", fail)
    else:
        monkeypatch.setattr(
            selection.os, "fsync" if stage == "flush" else "replace", fail
        )
    with pytest.raises(ValueError, match="Could not save selection"):
        TreatmentDataService().export_selection_average(
            state, "spectra", "0 0", session_id="s"
        )
    assert target.read_bytes() == b"previous"
    assert set(tmp_path.iterdir()) == {path, target}


def test_invalid_range_needs_no_frame_read(tmp_path, frames):
    state = _h5(tmp_path / "input.h5")
    with pytest.raises(ValueError, match="Invalid range"):
        TreatmentDataService().export_selection_average(
            state, "spectra", "bad range format", session_id="s"
        )
    assert frames == []


def test_reset_drops_completed_jobs_and_preserves_other_sessions(tmp_path):
    service = TreatmentDataService()
    path = tmp_path / "input.h5"
    state = _h5(path)
    service.get_selection_view(state, "active")
    info = service._get_opener_and_info(path)[1]
    result = np.ones((4, 3))
    service._store_od_result("active", result, info, path)
    empty = service.runtime_status("new")
    for i in range(128):
        job = f"job-{i}"
        if i % 2:
            service._store_od_result(job, result, info, path)
        service.reset_runtime(job)
        service.reset_runtime(job)
        assert service.runtime_status(job) == empty
    assert list(service._runtimes) == ["active"]
    assert service.runtime_status("active")["result_ready"]
    assert set(service._selection_frames._entries) == {"active"}
    service.reset_runtime()
    assert not service._runtimes and not service._selection_frames._entries
