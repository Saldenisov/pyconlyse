from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import struct
from unittest.mock import Mock, call

import numpy as np
import pytest

from utilities.dataio import HamamatsuFileOpener
from utilities.dataio import hamamatsu_his_calibration as calibration


WAVELENGTHS = [440.0, 500.0, 560.0]
FIRST_FRAME = np.arange(6, dtype="<i2").reshape(2, 3)


def write_his(
    path, *, mode=2, frame_count=1, payload=None, delays=(2.0, 3.0),
    x_field=None, y_reference=None, extra=b"", signature=b"IM",
):
    if x_field is None:
        x_field = (
            b'ScalingXType=1,ScalingXScale=1,ScalingXUnit="No unit",'
            b'ScalingXScalingFile="Other",'
        )
    y_prefix = b'ScalingYType=2,ScalingYScale=1,ScalingYUnit="ps",'
    if y_reference is None:
        template = b'ScalingYScalingFile="#%07d,%04d"'
        limit = 64 + len(x_field + y_prefix + template % (0, 2) + extra)
        y_reference = template % (limit, 2)
    header = x_field + y_prefix + y_reference + extra + struct.pack("<2f", *delays)
    fixed = bytearray(64)
    struct.pack_into(
        "<2s7H", fixed, 0, signature, len(header), 3, 2, 0, 0, mode, frame_count
    )
    if payload is None:
        payload = FIRST_FRAME.tobytes()
    path.write_bytes(fixed + header + payload)
    return path


def test_native_average_skips_truncated_second_frame(tmp_path):
    path = write_his(
        tmp_path / "synthetic.his",
        frame_count=2,
        payload=FIRST_FRAME.tobytes() + bytes(64) + b"\x01",
    )
    reader = HamamatsuFileOpener()
    progress = Mock()

    result = reader.average_map(path, progress)

    np.testing.assert_array_equal(result, FIRST_FRAME.T + 1)
    progress.assert_has_calls([call(1, 2)])
    assert progress.call_count == 1
    second, error = reader.read_map(path, 1)
    assert second is False
    assert "multiple of element size" in error


def test_native_legacy_pixel_format_defaults_to_signed_bytes(tmp_path):
    raw = np.array([3, -7, 5, 6, 12, 4], dtype=np.int8).reshape(2, 3)
    path = write_his(tmp_path / "synthetic.his", mode=0, payload=raw.tobytes())
    reader = HamamatsuFileOpener()

    pair, = reader.give_pair_maps(path)

    assert reader.paths[path].bytes_per_point == 1
    np.testing.assert_array_equal(pair[0].data, raw.T)
    np.testing.assert_array_equal(pair[1].data, raw.T)


def test_native_map_rejects_invalid_cached_pixel_width(tmp_path, caplog):
    path = write_his(tmp_path / "synthetic.his")
    reader = HamamatsuFileOpener()
    reader.add_critical_info(replace(reader.read_critical_info(path), bytes_per_point=3))

    with pytest.raises(Exception, match="Wrong bytes_per_point 3"):
        reader.read_map(path)
    assert "Wrong bytes_per_point 3" in caplog.text


@pytest.mark.parametrize(
    ("y_reference", "delays", "error"),
    [
        (b'ScalingYScalingFile="#bad"', (2, 3), "Invalid Hamamatsu time calibration reference"),
        (b'ScalingYScalingFile="#32,0002"', (2, 3), "does not match image height"),
        (b'ScalingYScalingFile="#9999999,0002"', (2, 3), "Truncated Hamamatsu time calibration"),
        (None, (2, np.inf), "Hamamatsu time calibration contains nonfinite values"),
    ],
)
def test_native_time_calibration_rejects_untrusted_pointers(tmp_path, y_reference, delays, error):
    path = write_his(tmp_path / "synthetic.his", y_reference=y_reference, delays=delays)
    reader = HamamatsuFileOpener()

    with pytest.raises(ValueError, match=error):
        reader.read_critical_info(path)
    frame, detail = reader.read_map(path)
    assert frame is False
    assert error in detail
    for maps in (reader.give_all_maps(path), reader.give_pair_maps(path)):
        with pytest.raises(StopIteration) as exhausted:
            next(maps)
        assert exhausted.value.value == (False, detail)


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"wavelengths": [500, 450, 480]}, "Invalid wavelength table"),
        ({"calibration_id": "with spaces", "valid_columns": (0, 2)}, "Invalid native calibration identity"),
        ({"calibration_id": "Hg", "valid_columns": (-1, 2)}, "Invalid native calibration identity"),
        ({"calibration_id": "x" * 65_536, "valid_columns": (0, 2)}, "native header limits"),
    ],
)
def test_invalid_spectral_calibration_preserves_original(tmp_path, kwargs, error):
    path = write_his(tmp_path / "synthetic.his")
    original = path.read_bytes()
    options = {"wavelengths": WAVELENGTHS, **kwargs}

    with pytest.raises(ValueError, match=error):
        calibration.embed_native_axes(path, **options)
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_wavelength_replacement_requires_explicit_override_and_preserves_pixels(tmp_path):
    path = write_his(tmp_path / "synthetic.his")
    calibration.embed_native_axes(path, WAVELENGTHS)

    before_change = path.read_bytes()
    replacement = [430.0, 480.0, 530.0]
    with pytest.raises(ValueError, match="different wavelength calibration"):
        calibration.embed_native_axes(path, replacement)
    assert path.read_bytes() == before_change

    calibration.embed_native_axes(
        path, replacement, replace_existing=True, calibration_id="Hg", valid_columns=(0, 2),
    )
    measurement, error = HamamatsuFileOpener().read_map(path)
    assert error == ""
    np.testing.assert_array_equal(measurement.data, FIRST_FRAME.T)
    np.testing.assert_array_equal(measurement.wavelengths, replacement)
    assert calibration.spectral_calibration_metadata(measurement.comments) == ("Hg", (0, 2))
    replaced = path.read_bytes()

    with pytest.raises(ValueError, match="different PyConlyse calibration metadata"):
        calibration.embed_native_axes(path, replacement, calibration_id="Hg-2", valid_columns=(0, 2))
    assert path.read_bytes() == replaced


@pytest.mark.parametrize(
    ("mutation", "error"),
    [
        ("foreign-signature", "Unsupported or incomplete native image data"),
        ("trailing-bytes", "Unexpected data after the native frames"),
        ("nonmonotonic-time", "Invalid native time calibration"),
        ("unknown-x-field", "Expected one supported X field"),
        ("nonstandard-y-pointer", "No supported native Y table"),
        ("other-pointer-outside-tables", "Invalid calibration offset"),
    ],
)
def test_native_writer_rejects_unsupported_layouts_and_removes_stage(tmp_path, mutation, error):
    path = tmp_path / "synthetic.his"
    if mutation == "foreign-signature":
        write_his(path, signature=b"XX")
    elif mutation == "trailing-bytes":
        write_his(path, payload=FIRST_FRAME.tobytes() + b"extra")
    elif mutation == "nonmonotonic-time":
        write_his(path, delays=(2, 2))
    elif mutation == "unknown-x-field":
        write_his(
            path,
            x_field=b'ScalingXType=99,ScalingXScale=1,ScalingXUnit="pixel",ScalingXScalingFile="Other",',
        )
    elif mutation == "nonstandard-y-pointer":
        write_his(path)
        # Keep the pointer's byte position but express it with six digits.
        info = HamamatsuFileOpener().read_critical_info(path)
        reference = f'ScalingYScalingFile="#{info.data_pos - 8:07d},0002"'.encode()
        swapped = f'ScalingYScalingFile="#{info.data_pos - 8:06d},0002" '.encode()
        path.write_bytes(path.read_bytes().replace(reference, swapped, 1))
    else:
        write_his(path, extra=b',AuxiliaryTable="#9999999,0001"')
    original = path.read_bytes()

    with pytest.raises(ValueError, match=error):
        calibration.embed_native_axes(path, WAVELENGTHS, zero_time=mutation in (
            "nonmonotonic-time", "nonstandard-y-pointer",
        ))
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_native_writer_rejects_foreign_extension(tmp_path):
    with pytest.raises(ValueError, match="Expected a native IMG or HIS file"):
        calibration.embed_native_axes(tmp_path / "synthetic.csv", WAVELENGTHS)


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("metadata", "Staged native file calibration did not verify"),
        ("frame", "Staged native file frame bytes did not verify"),
        ("changed-source", "Native file changed during calibration"),
    ],
)
def test_native_writer_verifies_stage_before_replacing_source(tmp_path, monkeypatch, failure, message):
    path = write_his(tmp_path / "synthetic.his")
    original = path.read_bytes()
    if failure == "metadata":
        read_info = HamamatsuFileOpener.read_critical_info

        def read_stage(self, file_path):
            info = read_info(self, file_path)
            if file_path != path:
                return replace(info, wavelengths=info.wavelengths + 1)
            return info

        monkeypatch.setattr(HamamatsuFileOpener, "read_critical_info", read_stage)
    else:
        copy_frames = calibration._copy_frames

        def changed_frame(source, target=None, *, size=None):
            digest = copy_frames(source, target, size=size)
            if target is not None:
                if failure == "frame":
                    target.seek(-1, 1)
                    target.write(b"\xff")
                else:
                    path.write_bytes(original + b"concurrent writer")
            return digest

        monkeypatch.setattr(calibration, "_copy_frames", changed_frame)

    with pytest.raises(ValueError, match=message):
        calibration.embed_native_axes(path, WAVELENGTHS)

    assert path.read_bytes() == (original + b"concurrent writer" if failure == "changed-source" else original)
    assert list(tmp_path.iterdir()) == [path]


def test_frame_copy_hashes_exact_payload_and_detects_premature_eof():
    rows = b"synthetic-pixels"
    target = BytesIO()
    assert calibration._copy_frames(BytesIO(rows), target) == sha256(rows).digest()
    assert target.getvalue() == rows
    with pytest.raises(ValueError, match="Truncated native pixel data"):
        calibration._copy_frames(BytesIO(rows), size=len(rows) + 1)


def test_native_writer_rejects_non_wavelength_x_calibration(tmp_path):
    path = tmp_path / "synthetic.his"
    text = (
        b'ScalingXType=2,ScalingXScale=1,ScalingXUnit="pixel",ScalingXScalingFile="#%07d,0003",'
        b'ScalingYType=2,ScalingYScale=1,ScalingYUnit="ps",ScalingYScalingFile="#%07d,0002"'
    )
    x_start = 64 + len(text % (0, 0))
    header = text % (x_start, x_start + 12) + struct.pack("<5f", 0.1, 0.2, 0.4, 2, 3)
    fixed = bytearray(64)
    struct.pack_into("<2s7H", fixed, 0, b"IM", len(header), 3, 2, 0, 0, 2, 1)
    original = fixed + header + FIRST_FRAME.tobytes()
    path.write_bytes(original)

    with pytest.raises(ValueError, match="Unsupported native spectral header"):
        calibration.embed_native_axes(path, WAVELENGTHS)
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]
