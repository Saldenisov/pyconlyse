from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import h5py
import numpy as np
import pytest

from utilities.dataio import vd2_paired_integrity as integrity
from utilities.dataio import vd2_paired_od as paired
from utilities.dataio import vd2_spectral_od as spectral


@pytest.mark.parametrize(
    ("frames", "intervals", "intensities", "message"),
    [
        ([1], [], None, "timed sequence with at least two frames"),
        ([1, 2], [], None, "timed sequence with at least two frames"),
        ([1, 2], [100.0], [1], "One probe reading is required per frame"),
    ],
)
def test_alternating_pairing_rejects_missing_frame_timing_or_probe(frames, intervals, intensities, message):
    with pytest.raises(ValueError, match=message):
        paired.pair_alternating_frames(
            frames, intervals, first_map_with_electrons=True, probe_intensities=intensities,
        )


def test_ordered_alternating_pair_can_omit_probe_values():
    (pair,), incomplete = paired.pair_alternating_frames(
        [np.ones((2, 2)), np.ones((2, 2)) * 2],
        [100.0],
        first_map_with_electrons=False,
    )
    assert incomplete == ()
    assert pair.absorption.probe_intensity is pair.base.probe_intensity is None
    assert (pair.absorption.camera_sequence, pair.base.camera_sequence) == (1, 0)


@pytest.mark.parametrize(
    ("sequence", "cycle", "message"),
    [(1, 2, "Camera sequence must increase"), (2, 0, "Accelerator cycle must increase")],
)
def test_tagged_pairing_rejects_out_of_order_frames(sequence, cycle, message):
    first = paired.TaggedFrame(1, 1, True, np.ones((2, 2)))
    second = paired.TaggedFrame(sequence, cycle, False, np.ones((2, 2)))
    with pytest.raises(ValueError, match=message):
        paired.pair_tagged_frames([first, second])


@pytest.fixture
def beam_pair():
    absorption = paired.TaggedFrame(0, 0, True, np.full((2, 2), 3.0), 2)
    base = paired.TaggedFrame(1, 0, False, np.full((2, 2), 5.0), 2)
    return paired.BeamPair(absorption, base)


@pytest.mark.parametrize(
    ("method", "options", "message"),
    [
        ("other", {}, "Unknown VD2 paired reduction"),
        ("matched_base", {"max_cycle_gap": 1}, "requires finite intensity and cycle-distance limits"),
        ("matched_base", {"max_cycle_gap": -1, "max_relative_mismatch": 0.1}, "requires finite intensity"),
    ],
)
def test_paired_reduction_checks_matching_parameters(beam_pair, method, options, message):
    with pytest.raises(ValueError, match=message):
        paired.reduce_paired_od(
            [beam_pair], np.zeros((2, 2)), np.ones((2, 2), dtype=bool), method=method, **options,
        )


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("numeric-roi", "ROI must be a nonempty Boolean mask"),
        ("wrong-cycle", "Expected ordered and uniquely tagged beam pairs"),
        ("wrong-shape", "Frame geometry does not match BRUIT"),
    ],
)
def test_paired_reduction_rejects_invalid_geometry_and_tags(beam_pair, problem, message):
    roi = np.ones((2, 2), dtype=bool)
    pair = beam_pair
    if problem == "numeric-roi":
        roi = np.ones((2, 2), dtype=int)
    elif problem == "wrong-cycle":
        pair = replace(pair, base=replace(pair.base, accelerator_cycle=1))
    else:
        pair = replace(pair, base=replace(pair.base, image=np.zeros((3, 2))))

    with pytest.raises(ValueError, match=message):
        paired.reduce_paired_od([pair], np.zeros((2, 2)), roi)


@pytest.mark.parametrize("where", ["absorption", "base"])
def test_probe_matching_reports_no_pair_without_finite_probe_readings(beam_pair, where):
    pair = replace(beam_pair, **{where: replace(getattr(beam_pair, where), probe_intensity=np.nan)})
    result = paired.reduce_paired_od(
        [pair],
        np.ones((2, 2)),
        np.ones((2, 2), dtype=bool),
        method="matched_base",
        max_cycle_gap=1,
        max_relative_mismatch=0.1,
    )
    assert result.used == ()
    assert result.unmatched == (0,)
    assert result.roi_mod is None
    np.testing.assert_array_equal(result.valid_count, np.zeros((2, 2)))


def test_paired_frame_at_bruit_level_contributes_no_pixel_counts(beam_pair):
    background = np.full((2, 2), 3.0)
    result = paired.reduce_paired_od([beam_pair], background, np.ones((2, 2), dtype=bool))

    assert result.unmatched == (0,)
    assert not result.valid_count.any()
    assert np.isnan(result.od).all()


@pytest.fixture
def paired_h5(tmp_path):
    with h5py.File(tmp_path / "synthetic.h5", "w") as archive:
        archive["wavelengths"] = [450, 490, 530, 570]
        archive["timedelays"] = [-3, -1, 0, 1]
        archive["beam_on"] = [1, 0, 1, 0]
        archive["camera_sequence"] = [10, 11, 12, 13]
        archive["camera_timestamp_ms"] = [20, 120, 220, 320]
        archive["background"] = np.ones((4, 4))
        archive["raw_data"] = np.full((4, 4, 4), 5.0)
        metadata = archive.create_group("metadata")
        metadata.attrs.update(status="completed", frame_count=4, pair_count=2)
        yield archive


@pytest.mark.parametrize(
    ("attr", "value", "message"),
    [
        ("frame_count", -1, "Invalid paired H5 frame_count marker"),
        ("configuration", "[]", "Invalid paired H5 acquisition configuration"),
        ("configuration", '{"first_map_with_electrons": 1}', "Invalid first-frame phase"),
    ],
)
def test_paired_integrity_rejects_inconsistent_metadata(paired_h5, attr, value, message):
    paired_h5["metadata"].attrs[attr] = value
    with pytest.raises(ValueError, match=message):
        integrity.inspect_paired_prefix(paired_h5)


def test_h5_embedded_bruit_geometry_must_agree_with_axes(paired_h5):
    del paired_h5["background"]
    paired_h5["background"] = np.ones((3, 4))
    with pytest.raises(ValueError, match="embedded Bruit geometry"):
        integrity.inspect_paired_prefix(paired_h5)


def test_interrupted_h5_without_frame_commit_marker_cannot_be_read(paired_h5):
    metadata = paired_h5["metadata"].attrs
    del metadata["frame_count"]
    metadata["status"] = "failed"
    with pytest.raises(ValueError, match="missing its frame_count marker"):
        integrity.inspect_paired_prefix(paired_h5)


@pytest.mark.parametrize("declared_pairs", [0, 1])
def test_unstarted_paired_archive_with_no_raw_frames_cannot_publish(paired_h5, declared_pairs):
    metadata = paired_h5["metadata"].attrs
    metadata.update(frame_count=0, pair_count=declared_pairs)
    for dataset in ("beam_on", "camera_sequence", "camera_timestamp_ms", "raw_data"):
        del paired_h5[dataset]
        if dataset != "raw_data":
            paired_h5[dataset] = np.array([], dtype=int)
    prefix = integrity.inspect_paired_prefix(paired_h5)

    assert prefix.frames == prefix.pairs == 0
    assert prefix.problem == ("paired H5 declares pairs without raw frames" if declared_pairs else "")
    with pytest.raises(ValueError, match=prefix.problem or "only complete ABS/BASE pairs"):
        integrity.require_finalized_pairs(paired_h5)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ({"source": "synthetic", "start": True, "stop": 2}, "Invalid pre-pulse reference window"),
        ({"source": "synthetic", "start": 2, "stop": 1}, "Invalid pre-pulse reference window"),
    ],
)
def test_reference_windows_require_ordered_integer_rows(value, message):
    with pytest.raises(ValueError, match=message):
        spectral.reference_window(value, "synthetic")


def test_spectral_reference_columns_require_span_within_detector():
    with pytest.raises(ValueError, match="Invalid spectral-reference wavelength columns"):
        spectral.reference_columns({"column_start": 1, "column_stop": 8}, 4)


@pytest.mark.parametrize(
    ("metadata", "result", "message"),
    [
        ({"spectral_reference": "[]"}, None, "Invalid spectral reference in paired H5"),
        ({"spectral_reference": '{"start": 0, "stop": 4}'}, None, "Invalid spectral-reference time rows"),
        ({"configuration": '{"band": {"monitor_start": 2, "monitor_rows": 3}}'}, None, None),
        ({"configuration": '{"band": []}'}, None, None),
        ({"configuration": '{"band": {"monitor_start": 0, "monitor_rows": 2}}'}, {"start": 0, "stop": 2}, None),
    ],
)
def test_recorded_spectral_reference_distinguishes_invalid_and_missing(metadata, result, message):
    if message:
        with pytest.raises(ValueError, match=message):
            spectral.recorded_paired_reference(metadata, 4, 4)
    else:
        assert spectral.recorded_paired_reference(metadata, 4, 4) == result


@pytest.mark.parametrize(
    ("axis", "message"),
    [
        ([450, 480, 550], "at least three time rows and four wavelengths"),
        ([450, 490, 530, 570], "fewer than four detector columns"),
    ],
)
def test_default_reference_must_include_enough_calibrated_columns(paired_h5, axis, message):
    del paired_h5["wavelengths"]
    paired_h5["wavelengths"] = axis
    paired_h5["metadata"].attrs["machine_before"] = json.dumps(
        {"streak_control": {"values": {"wavelength_nm": 900}}}
    )
    with pytest.raises(ValueError, match=message):
        spectral.default_reference(paired_h5)


@pytest.mark.parametrize("detail", ["", "decoder rejected payload"])
def test_nonh5_frame_adapter_identifies_failed_read(tmp_path, detail):
    opener = SimpleNamespace(read_map=Mock(return_value=(False, detail)))
    info = SimpleNamespace(number_maps=2)
    with spectral.maps(opener, tmp_path / "synthetic.his", info, h5py) as (indices, read, handle):
        np.testing.assert_array_equal(indices, [0, 1])
        assert handle is None
        with pytest.raises(ValueError, match=detail or "Could not read frame 2"):
            read(1)


def test_native_spectral_reader_reinterprets_signed_sensor_counts(tmp_path):
    signed = np.array([[-1, -32768], [1, 2]], dtype="<i2")
    opener = SimpleNamespace(read_map=Mock(return_value=(SimpleNamespace(data=signed), "")))
    with spectral.maps(opener, tmp_path / "synthetic.his", SimpleNamespace(number_maps=1), h5py) as (_, read, _):
        result = read(0)
    assert result.dtype.kind == "u"
    np.testing.assert_array_equal(result, [[65535, 32768], [1, 2]])


def test_legacy_h5_parity_uses_original_acquisition_indices(tmp_path):
    with h5py.File(tmp_path / "compact.h5", "w") as archive:
        archive["raw_data"] = np.zeros((3, 3, 3))
        archive.create_group("metadata").attrs["kept_indices"] = [1, 3, 6]
        absorption, base = spectral.paired_frames(np.arange(3), archive, True)
        np.testing.assert_array_equal(absorption, [2])
        np.testing.assert_array_equal(base, [0, 1])
        archive.create_group("map_selection")["included"] = [True, True, True]
        absorption, base = spectral.paired_frames(np.arange(3), archive, True)
        np.testing.assert_array_equal(absorption, [0, 2])
        np.testing.assert_array_equal(base, [1])


@pytest.mark.parametrize(
    ("abs_indices", "base_frame", "window", "message"),
    [
        ([], np.ones((4, 4)), (0, 2), "requires active ABS and BASE"),
        ([0], np.ones((4, 4)), (0, 4), "must end before the last time row"),
        ([0], np.ones((3, 4)), (0, 2), "frame shapes do not match"),
        ([0], np.zeros((4, 4)), (0, 2), "BASE has no positive intensity"),
        ([0], np.ones((4, 4)), (0, 2), "No usable ABS/BASE matches"),
    ],
)
def test_spectral_reduction_rejects_missing_geometry_or_signal(abs_indices, base_frame, window, message):
    with pytest.raises(ValueError, match=message):
        spectral.calculate(
            (abs_indices, lambda _index: np.zeros((4, 4))),
            ([0], lambda _index: base_frame),
            np.zeros((4, 4)),
            spectral.SPECTRAL_SUM,
            spectral.log10_ratio,
            window,
        )


@pytest.mark.parametrize("frame_stride", [None, 2], ids=["brightness", "local-cadence"])
def test_spectral_reference_rescales_frames_with_bounded_reloads(frame_stride):
    valid_ids = list(range(9))
    abs_ids = np.array([*valid_ids, 9, 1000])
    noise = np.ones((4, 4))

    def read_base(index):
        return noise + 2.0 ** index

    def read_abs(index):
        if index == 9:
            return noise.copy()
        base = read_base(index if index != 1000 else 0)
        signal = base - noise
        signal[:, 2:] /= 2
        return noise + signal

    read = Mock(side_effect=read_base)
    result = spectral.calculate(
        (abs_ids, read_abs),
        (valid_ids, read),
        noise,
        spectral.SPECTRAL_INDIVIDUAL,
        spectral.log10_ratio,
        (0, 2),
        frame_stride=frame_stride,
        column_window=(1, 3),
    )

    expected = np.tile([0, 0, np.log10(2), np.log10(2)], (4, 1))
    np.testing.assert_allclose(result, expected, atol=1e-14)
    expected_reads = [call(index) for index in valid_ids] * 2
    if frame_stride is None:
        # The ninth selected frame evicts frame zero, which must be reloaded.
        expected_reads.append(call(0))
    assert read.call_args_list == expected_reads


def test_spectral_ratio_rejects_broadcasting():
    with pytest.raises(ValueError, match="Numerator and denominator shapes do not match"):
        spectral.log10_ratio(np.ones((4, 3)), np.ones(3))


@pytest.mark.parametrize(
    ("indices", "mode", "background", "message"),
    [
        ([0, 1], "individual", np.ones((3, 4)), "Bruit does not match"),
        ([0, 1], "weighted", None, "Unsupported paired calculation mode"),
        ([0, 3], "individual", None, "No complete active ABS/BASE pairs"),
    ],
)
def test_paired_h5_reduction_validates_source_before_reading(paired_h5, indices, mode, background, message):
    read = Mock(side_effect=AssertionError("premature frame read"))
    with pytest.raises(ValueError, match=message):
        spectral.paired_od(paired_h5, np.array(indices), read, mode, background=background)
    read.assert_not_called()


def test_detect_paired_h5_handles_wrong_suffix_invalid_archive_and_valid_file(tmp_path, paired_h5):
    path = tmp_path / "corrupt.h5"
    path.write_bytes(b"not HDF5")
    assert not spectral.is_paired_h5(path)
    assert not spectral.is_paired_h5(path.with_suffix(".raw"))
    paired_h5.flush()
    assert spectral.is_paired_h5(tmp_path / "synthetic.h5")
