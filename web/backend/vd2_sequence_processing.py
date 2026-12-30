"""Lossless post-phase conversion using the Data Treatment H5 format."""

from __future__ import annotations

import os
import stat
from contextlib import closing
from multiprocessing import get_context
from pathlib import Path
from shutil import copyfileobj
from time import monotonic

from vd2_instrument_metadata import write_sequence_metadata
from vd2_measurement_protocol import PhaseRequest, Vd2ProtocolError
from vd2_project_manifest import fingerprint
from vd2_publication import new_artifact


def check_new_sequence(request: PhaseRequest) -> None:
    """Reject existing phase artifacts before starting another acquisition."""
    source = Path(request.his_path)
    for path in (source, source.with_suffix(".h5")):
        if path.exists():
            raise Vd2ProtocolError(
                f"Phase file already exists; choose a new run name: {path}"
            )


def _publish_verified_h5(staged: Path, output: Path) -> None:
    with new_artifact(output) as sibling:
        with sibling.open("wb") as destination, staged.open("rb") as source:
            copyfileobj(source, destination)


def process_saved_sequence(request: PhaseRequest, progress=None) -> dict:
    # Lazy imports keep passive acquisition status independent of H5 dependencies.
    import h5py
    import numpy as np
    from treatment_service import TreatmentDataService
    from utilities.dataio.hamamatsu_file_opener import HamamatsuFileOpener
    from utilities.dataio.hamamatsu_his_calibration import (
        embed_his_wavelengths,
        time_origin_metadata,
    )
    from vd2_his_timing import read_frame_timestamps_ms, validate_frame_rate

    source = Path(request.his_path)
    output = source.with_suffix(".h5")
    report = progress or (lambda _: None)
    opener = HamamatsuFileOpener()
    original = opener.read_critical_info(source)
    if original.number_maps != request.frames_per_his:
        raise Vd2ProtocolError(f"HIS contains {original.number_maps} frames; expected {request.frames_per_his}; original retained")
    if request.spectral_axis_nm is not None:
        if output.exists() and (original.scaling_xunit != 'nm'
                                or not np.array_equal(original.wavelengths, request.spectral_axis_nm)):
            raise Vd2ProtocolError("Existing H5 prevents recalibrating the source HIS; both files retained")
        embed_his_wavelengths(source, request.spectral_axis_nm,
                              calibration_id=request.spectral_calibration_id,
                              valid_columns=request.spectral_valid_columns,
                              replace_existing=request.spectral_valid_columns is not None and not output.exists(),
                              zero_time=not output.exists())
    elif not output.exists():
        embed_his_wavelengths(source, zero_time=True)
    opener = HamamatsuFileOpener()
    source_identity = fingerprint(source)
    info = opener.read_critical_info(source)
    count = int(info.number_maps)
    wavelengths = info.wavelengths
    origin = time_origin_metadata(info.header)
    if np.asarray(info.timedelays)[0] != 0:
        raise Vd2ProtocolError("Saved HIS time axis does not start at zero; original retained")
    if wavelengths.shape != (info.wavelengths_length,):
        raise Vd2ProtocolError("Spectral calibration width does not match HIS; HIS retained")
    if count != request.frames_per_his:
        raise Vd2ProtocolError(
            f"HIS contains {count} frames; expected {request.frames_per_his}; "
            "HIS retained"
        )
    clock_timestamps = None
    if request.direct_rate_hz is not None:
        clock_timestamps = read_frame_timestamps_ms(source, count)
        if count > 1:
            validate_frame_rate(clock_timestamps, request.direct_rate_hz)

    def verify(path, start_percent):
        with h5py.File(path, "r") as handle:
            raw = handle["raw_data"]
            expected_shape = (count, info.wavelengths_length, info.timedelays_length)
            if raw.shape != expected_shape or raw.compression != "gzip":
                raise Vd2ProtocolError(
                    "Converted H5 shape/compression is invalid; HIS retained"
                )
            if "metadata" not in handle or (
                "map_selection/included" in handle and not np.all(handle["map_selection/included"][:])
            ):
                raise Vd2ProtocolError("H5 contains an incomplete or cleaned selection; HIS retained")
            for name in ("timedelays", "wavelengths"):
                if not np.array_equal(handle[name], wavelengths if name == "wavelengths" else info.timedelays):
                    raise Vd2ProtocolError(
                        f"Converted {name} differ from HIS; HIS retained"
                    )
            if request.spectral_axis_nm is not None and (
                handle["wavelengths"].attrs.get("unit") != "nm"
                or handle["timedelays"].attrs.get("unit") != info.scaling_yunit
                or handle["metadata"].attrs.get("spectral_calibration_id") != request.spectral_calibration_id
            ):
                raise Vd2ProtocolError("Converted calibration metadata differs from HIS; HIS retained")
            if request.spectral_valid_columns is not None:
                attrs = handle["wavelengths"].attrs
                if tuple(attrs.get("calibration_valid_columns", ())) != request.spectral_valid_columns:
                    raise Vd2ProtocolError("Measured wavelength span differs from HIS; HIS retained")
            if clock_timestamps is not None and (
                "camera_timestamp_ms" not in handle
                or not np.array_equal(handle["camera_timestamp_ms"][:], clock_timestamps)
                or handle["metadata"].attrs.get("trigger_rate_hz") != request.direct_rate_hz
            ):
                raise Vd2ProtocolError("Converted frame timestamps differ from HIS; HIS retained")
            total = np.zeros(raw.shape[1:], dtype=np.float64) if request.fluorescence else None
            buffer = np.empty(raw.shape[1:], dtype=raw.dtype)
            verified = 0
            with closing(opener.give_all_maps(source)) as frames:
                for index, measurement in enumerate(frames):
                    if index >= count:
                        raise Vd2ProtocolError("More HIS frames than expected; HIS retained")
                    raw.read_direct(buffer, source_sel=np.s_[index, :, :])
                    if measurement is False or not np.array_equal(buffer, measurement.data):
                        raise Vd2ProtocolError(f"H5 frame {index + 1} verification failed; HIS retained")
                    if total is not None:
                        total += measurement.data
                    verified += 1
                    report(start_percent + (94 - start_percent) * verified // count)
                    del measurement
            if verified != count:
                raise Vd2ProtocolError("Incomplete HIS verification; HIS retained")
            if total is not None:
                total /= count
            return total
    def verify_existing():
        try:
            identity = fingerprint(output)
            verify(output, 50)
            return identity
        except Exception as exc:
            raise Vd2ProtocolError(f"H5 already exists and does not match this HIS; both files retained: {output}: {exc}") from exc

    treatment = {}

    def write_verified(staged):
        # The converter replaces its target with a completed temporary H5.
        # Preserve the sibling's normal creation mode on POSIX.
        mode = stat.S_IMODE(staged.stat().st_mode) if os.name != "nt" else None
        TreatmentDataService().convert_file_to_h5(
            source, staged, progress_callback=lambda current, total: report(50 * current // max(1, total)),
        )
        if mode is not None:
            staged.chmod(mode)
        if request.spectral_axis_nm is not None or origin is not None or clock_timestamps is not None:
            with h5py.File(staged, "r+") as handle:
                if request.spectral_axis_nm is not None:
                    handle["wavelengths"].attrs["unit"] = "nm"
                    handle["timedelays"].attrs["unit"] = info.scaling_yunit
                    handle["metadata"].attrs["spectral_calibration_id"] = request.spectral_calibration_id
                    if request.spectral_valid_columns is not None:
                        handle["wavelengths"].attrs["calibration_valid_columns"] = request.spectral_valid_columns
                        handle["wavelengths"].attrs["calibration_outside_span"] = "model_extrapolation"
                if origin is not None:
                    handle["timedelays"].attrs["unit"] = info.scaling_yunit
                    handle["timedelays"].attrs["original_first_value"] = origin
                if clock_timestamps is not None:
                    timestamps = handle.create_dataset("camera_timestamp_ms", data=clock_timestamps)
                    timestamps.attrs["unit"] = "ms"
                    timestamps.attrs["source"] = "DCAM"
                    handle["metadata"].attrs["trigger_rate_hz"] = request.direct_rate_hz
        mean = verify(staged, 50)
        with h5py.File(staged, "r+") as handle:
            metadata = handle["metadata"].attrs
            phases = {"BRUIT": "NOISE", "ABSORPTION": "ABS", "BASE": "BASE", "FLUORESCENCE": "FLUORESCENCE"}
            metadata["phase"] = phases[request.phase]
            metadata["measurement_type"] = "fluorescence" if request.fluorescence else "absorption"
            write_sequence_metadata(metadata, request)
            if request.photodiode:
                from vd2_phase_waveforms import attach_phase_traces
                attach_phase_traces(handle, request)
            from vd2_sample_notes import write_sample_notes
            write_sample_notes(handle["metadata"], request.sample_description, getattr(request, "sample_voice", None))
            if request.fluorescence:
                metadata["probe_flash"] = False
                metadata["burst"] = False
                if request.phase == "FLUORESCENCE":
                    metadata["bruit_reference"] = request.reuse_bruit
                    try:
                        from vd2_fluorescence import embed_map
                        embed_map(handle, Path(request.output_root), mean)
                    except (OSError, KeyError, ValueError, TypeError) as exc:
                        treatment.update(treatment_status="failed", treatment_warning=f"Fluorescence: {exc}")
                else:
                    handle.create_dataset("bruit_mean", data=mean, compression="gzip", compression_opts=1)
            metadata["frames_requested"] = request.frames_per_his
            metadata["lossless_verified"] = True
            metadata["source_his_name"] = source.name
            metadata["source_his_sha256"] = source_identity["sha256"]
            metadata["source_his_size_bytes"] = source_identity["size_bytes"]
            metadata["source_his_retention_policy"] = "delete_after_verified_h5_and_manifest"
        return fingerprint(staged)

    if output.exists():
        verified_identity = verify_existing()
    else:
        verified_identity = None
        try:
            # Convert in the output directory so publication only needs a
            # no-replace rename/link after the verified bytes are flushed.
            with new_artifact(output) as staged:
                verified_identity = write_verified(staged)
        except FileExistsError:
            if verified_identity is None:
                raise
            verified_identity = verify_existing()
    if fingerprint(source) != source_identity or fingerprint(output) != verified_identity:
        raise Vd2ProtocolError("HIS or published H5 changed during verification; HIS retained")
    if request.trace_file:
        from vd2_phase_waveforms import retire_phase_traces
        retire_phase_traces(request, output)
    if request.phase == "FLUORESCENCE" and not treatment:
        try:
            from vd2_fluorescence import export_map
            dat = export_map(request.output_root, request.run_name, output)
            treatment.update(treatment_status="completed", dat_paths={"fluorescence": dat})
        except (OSError, KeyError, ValueError, TypeError) as exc:
            treatment.update(treatment_status="failed", treatment_warning=f"Fluorescence DAT: {exc}")
    report(100)
    return {**treatment, "h5_path": str(output), "frame_count": count,
            "lossless_verified": True, "source_his_retained": True,
            "source_his_cleanup_pending": True, "source_his_fingerprint": source_identity,
            "h5_fingerprint": verified_identity}


def _conversion_worker(request, pipe):
    with pipe:
        last_percent = -1

        def report(value):
            nonlocal last_percent
            if value > last_percent:
                pipe.send(("progress", value))
                last_percent = value

        try:
            result = process_saved_sequence(request, report)
        except Exception as exc:
            pipe.send(("error", str(exc)))
        else:
            pipe.send(("result", result))


def process_saved_sequence_in_worker(request, progress):
    """Run HDF5 work outside the camera and Web processes; retain HIS on failure."""
    context = get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    with receive, send:
        process = context.Process(target=_conversion_worker, args=(request, send), name="vd2-his-to-h5")
        process.start()
        send.close()
        try:
            deadline = monotonic() + 1200
            while monotonic() < deadline:
                if receive.poll(0.2):
                    try:
                        kind, value = receive.recv()
                    except EOFError:
                        break
                    if kind == "progress":
                        progress(value)
                    elif kind == "result":
                        return value
                    else:
                        raise Vd2ProtocolError(value)
                elif not process.is_alive():
                    break
            raise Vd2ProtocolError("H5 worker stopped or timed out before verification; HIS retained")
        finally:
            process.join(1)
            if process.is_alive():
                process.terminate()
                process.join(5)
                if process.is_alive():
                    process.kill()
                    process.join(2)
            if not process.is_alive():
                process.close()


def retire_source_his(request: PhaseRequest, conversion: dict) -> dict:
    """Remove only the unchanged source of a durably recorded, verified H5."""
    source = Path(request.his_path)
    output = source.with_suffix(".h5")
    if (conversion.get("lossless_verified") is not True
            or str(output) != conversion.get("h5_path")
            or not conversion.get("h5_fingerprint") or not conversion.get("source_his_fingerprint")):
        raise Vd2ProtocolError("Verified conversion provenance is missing; HIS retained")
    if fingerprint(output) != conversion["h5_fingerprint"]:
        raise Vd2ProtocolError("Verified H5 changed before source cleanup; HIS retained")
    if not source.exists():
        return {"source_his_retained": False, "source_his_cleanup_pending": False,
                "source_his_cleanup_status": "already_absent"}
    if fingerprint(source) != conversion["source_his_fingerprint"]:
        raise Vd2ProtocolError("HIS changed after conversion; source retained")
    try:
        source.unlink()
    except OSError as exc:
        return {"source_his_retained": True, "source_his_cleanup_pending": False,
                "source_his_cleanup_status": "retained", "cleanup_warning": f"H5 verified, but HIS could not be removed: {exc}"}
    return {"source_his_retained": False, "source_his_cleanup_pending": False,
            "source_his_cleanup_status": "removed"}
