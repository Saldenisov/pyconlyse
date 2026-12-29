"""The previous archive must survive cancellation and malformed conversion input."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")
BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_service import TreatmentDataService


def _legacy_h5(path):
    raw = np.arange(60, dtype=np.uint16).reshape(5, 3, 4)
    with h5py.File(path, "w") as handle:
        handle["raw_data"] = raw
        handle["wavelengths"] = [550, 525, 500, 475]
        handle["timedelays"] = [0, 0.1, 0.3]
    return raw


@pytest.mark.parametrize("in_place", [True, False])
def test_abort_preserves_original_files_and_closes_reader(tmp_path, in_place):
    source = tmp_path / "input.h5"
    destination = source if in_place else tmp_path / "existing.h5"
    _legacy_h5(source)
    if not in_place:
        destination.write_bytes(b"existing output")
    original = {p: p.read_bytes() for p in tmp_path.iterdir()}

    def cancel(current, total):
        assert total == 5
        if current == 3:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        TreatmentDataService().convert_file_to_h5(source, destination, cancel)
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == original
    with h5py.File(source, "r+") as check:
        assert len(check["raw_data"]) == 5


def test_in_place_conversion_publishes_only_after_reader_closes(tmp_path):
    source = tmp_path / "legacy.h5"
    raw = _legacy_h5(source)
    original = source.read_bytes()

    def progress(current, total):
        assert source.read_bytes() == original

    summary = TreatmentDataService().convert_file_to_h5(source, source, progress)
    assert summary["output_path"] == str(source)
    assert list(tmp_path.iterdir()) == [source]
    with h5py.File(source) as handle:
        assert handle["raw_data"].compression == "gzip"
        np.testing.assert_array_equal(handle["raw_data"][:], raw.transpose(0, 2, 1))
        np.testing.assert_array_equal(
            handle["map_selection/included"][:], np.ones(5, dtype=bool)
        )


@pytest.mark.parametrize("shapes", [[(2, 3)], [(2, 3), (1, 3)], [(2, 3)] * 3])
def test_conversion_rejects_missing_extra_and_broadcastable_maps(
    tmp_path, monkeypatch, shapes
):
    source = tmp_path / "input.img"
    source.touch()
    target = tmp_path / "new.h5"
    service = TreatmentDataService()
    info = SimpleNamespace(number_maps=2, wavelengths=[400, 500], timedelays=[0, 1, 2])
    opener = SimpleNamespace(
        give_all_maps=lambda _: (
            SimpleNamespace(data=np.ones(shape)) for shape in shapes
        )
    )
    monkeypatch.setattr(service, "_get_opener_and_info", lambda _: (opener, info))
    with pytest.raises(ValueError, match="Expected 2 maps|inconsistent dimensions"):
        service.convert_file_to_h5(source, target)
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize("in_place", [True, False])
def test_recompression_preserves_vd2_context_and_paired_result(tmp_path, in_place):
    from utilities.dataio.vd2_spectral_od import read_paired_od

    source = tmp_path / "paired.h5"
    output = source if in_place else tmp_path / "converted.h5"
    raw = _legacy_h5(source)
    with h5py.File(source, "a") as handle:
        handle.attrs["measurement_type"] = "absorption"
        handle["timedelays"].attrs["unit"] = "us"
        handle["raw_data"].attrs["detector"] = "C13410"
        handle["beam_on"] = [True, False, True, False, True]
        handle["camera_sequence"] = np.arange(len(raw)) + 100
        handle["background"] = np.zeros((4, 3))
        metadata = handle.create_group("metadata")
        metadata.attrs.update(
            phase="PAIRED",
            description="original",
            source_file="capture.his",
            sample_description="air",
            machine_before='{"gain":10}',
            compression="none",
        )
        voice = metadata.create_dataset(
            "voice_note", data=np.array([9, 7, 5], dtype="u1")
        )
        voice.attrs["mime"] = "audio/webm"
        traces = handle.create_group("oscilloscope/C2")
        traces.create_dataset("samples", data=raw, compression="gzip")
        traces.attrs["unit"] = "V"
        handle["scope_reference"] = h5py.SoftLink("/oscilloscope/C2")
    expected = read_paired_od(source, "averaged")[0]
    TreatmentDataService().convert_file_to_h5(source, output)
    with h5py.File(output, "r") as handle:
        assert handle.attrs["measurement_type"] == "absorption"
        assert handle["timedelays"].attrs["unit"] == "us"
        assert handle["raw_data"].attrs["detector"] == "C13410"
        assert handle["metadata"].attrs["phase"] == "PAIRED"
        assert handle["metadata"].attrs["description"] == "original"
        assert handle["metadata"].attrs["source_file"] == "capture.his"
        assert handle["metadata"].attrs["compression"] == "gzip"
        assert handle["metadata"].attrs["sample_description"] == "air"
        assert handle["metadata"].attrs["machine_before"] == '{"gain":10}'
        np.testing.assert_array_equal(handle["metadata/voice_note"][:], [9, 7, 5])
        assert handle["metadata/voice_note"].attrs["mime"] == "audio/webm"
        np.testing.assert_array_equal(
            handle["camera_sequence"][:], np.arange(len(raw)) + 100
        )
        np.testing.assert_array_equal(handle["scope_reference/samples"][:], raw)
        assert handle["oscilloscope/C2/samples"].compression == "gzip"
        assert handle["oscilloscope/C2"].attrs["unit"] == "V"
    actual = read_paired_od(output, "averaged")[0]
    assert actual.tobytes() == expected.tobytes()
