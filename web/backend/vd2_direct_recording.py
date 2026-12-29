"""Record finite VD2 sequences through the synchronized Tango DCAM buffer."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
from time import monotonic, sleep
from uuid import uuid4

import numpy as np

from DeviceServers.cameras.hamamatsu_streak.spectral_calibration import wavelength_calibration
from DeviceServers.instruments.dg645.vd2_timing import ACCELERATOR_TRIGGER_SOURCE, uses_flash_lamp
from vd2_his_timing import verify_frame_rate
from vd2_publication import publish_new
from vd2_measurement_protocol import Vd2ProtocolError


TIME_CALIBRATION_DIR = Path(__file__).resolve().parents[1] / "pump_probe/config"
FRAME_METADATA_BYTES = struct.calcsize("<qq")


@lru_cache(maxsize=1)
def _time_calibrations():
    profiles = {}
    for path in sorted(TIME_CALIBRATION_DIR.glob("vd2_dcam_time_axis_*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        for entry in document.get("profiles", [document]):
            time_range = entry["time_range"]
            if time_range in profiles:
                raise Vd2ProtocolError(f"Duplicate VD2 time calibration for {time_range}")
            profiles[time_range] = {"camera": document["camera"], "unit": document["unit"], **entry}
    return profiles


def recording_time_profile(time_range):
    profiles = _time_calibrations()
    if time_range not in profiles:
        available = ", ".join(profiles) or "none installed"
        raise Vd2ProtocolError(f"No calibrated VD2 time axis for {time_range}. Available sweeps: {available}")
    return profiles[time_range]


def recording_axes(configuration):
    profile = recording_time_profile(configuration["time_range"])
    camera = configuration["camera"]
    x0, x1, y0, y1, xbin, ybin = camera["roi"]
    model, serial = camera["model"].strip(), str(camera["serial"]).strip()
    if re.fullmatch(r"[0-9]+", serial):
        serial = f"S/N: {serial}"
    geometry = {"CameraName": model, "SerialNumber": serial, "BinningKeyVal": f"{xbin} x {ybin}",
                "HOffs": str(x0 // xbin), "HWidth": str((x1 - x0) // xbin),
                "VOffs": str(y0 // ybin), "VWidth": str((y1 - y0) // ybin)}
    if geometry != profile["camera"] or (x0 % xbin or y0 % ybin) or profile["unit"] != "us":
        raise Vd2ProtocolError(f"DCAM does not match the calibrated {profile['time_range']} camera geometry")
    delays = np.asarray(profile["values_us"], dtype="<f4")
    if (delays.shape != (int(geometry["VWidth"]),) or not np.isfinite(delays).all()
            or delays[0] != 0 or not np.all(np.diff(delays) > 0)):
        raise Vd2ProtocolError(f"Invalid calibrated {profile['time_range']} time axis")
    header = "[Camera]," + ",".join(f'{key}="{value}"' for key, value in geometry.items()) + "\r\n"
    optics_device = configuration["kymera_device"]
    machine = {"devices": {optics_device: {"values": configuration["optics"]}}}
    spectral = wavelength_calibration(header, machine, optics_device)
    return header, spectral, delays, profile


def reference_calibration_key(axes, configuration):
    wavelengths, spectral_id, columns = axes[1]
    delays = axes[2]
    timing = configuration.get("dg_delay_seconds", {})
    signature = [spectral_id, [int(column) for column in columns], np.asarray(wavelengths).tolist(),
                 delays.tolist(), axes[3]["id"], timing.get("a"), timing.get("e")]
    return sha256(json.dumps(signature, allow_nan=False).encode("utf-8")).hexdigest()


def verify_planned_gain(configuration, expected):
    if expected is not None:
        measured = configuration.get("camera", {}).get("mcp_gain")
        if type(measured) is not int or measured != expected:
            raise Vd2ProtocolError(f"Planned II-Gain {expected}, camera reported {measured}. Check VD2 and Bruit.")


def verify_sample_reference(configuration, request):
    if request.cherenkov is None:
        return
    from web.backend.vd2_live_od import background_key
    trace = request.cherenkov
    normalized = {**configuration, "camera": {**configuration["camera"], "mcp_gain": 0}}
    if (trace["camera_key"] != background_key({"preview_configuration": normalized})
            or trace["key"] != request.reference_calibration_key or trace["gain"] != request.expected_mcp_gain):
        raise Vd2ProtocolError("The camera or Kymera configuration differs from the Cherenkov record")


def verify_reference_calibration(axes, configuration, expected):
    if expected is not None and reference_calibration_key(axes, configuration) != expected:
        raise Vd2ProtocolError("Spectral or time calibration changed. Confirm the spectral reference again in Live.")


def _native_header(width, height, count, time_ms, comments=0):
    fixed = bytearray(64)
    struct.pack_into("<2s7H", fixed, 0, b"IM", comments, width, height, 0, 0, 3, count)
    struct.pack_into("<d", fixed, 22, time_ms)
    return fixed


def _native_comment(header, spectral, delays, profile):
    wavelengths, spectral_id, bounds = spectral
    if bounds is None:
        raise Vd2ProtocolError("The spectral calibration must identify its measured detector span")
    low, high = bounds
    labels = (header + '[Scaling],ScalingXType=2,ScalingXScale=1,ScalingXUnit="nm",'
              'ScalingXScalingFile="#{x:07d},{width:04d}",ScalingYType=2,ScalingYScale=1,'
              'ScalingYUnit="us",ScalingYScalingFile="#{y:07d},{height:04d}"\r\n'
              f'[PyConlyseSpectral],ID="{spectral_id}",ValidColumns="{low},{high}"\r\n'
              f'[PyConlyseTime],OriginalFirst="{profile["original_first_us"]}",ID="{profile["id"]}"\r\n')
    x_table = np.asarray(wavelengths, dtype="<f4").tobytes()
    y_table = delays.tobytes()
    size = len(labels.format(x=0, y=0, width=len(wavelengths), height=len(delays)).encode("ascii"))
    x_pos = 64 + size
    comments = labels.format(x=x_pos, y=x_pos + len(x_table), width=len(wavelengths), height=len(delays))
    return comments.encode("ascii") + x_table + y_table


def _write_sequence(path, count, axes, frames, rate):
    header, spectral, delays, profile = axes
    width, height = len(spectral[0]), len(delays)
    comment = _native_comment(header, spectral, delays, profile)
    previous_stamp = previous_time = None
    with path.open("xb") as stream:
        counts = None
        for index in range(count):
            timestamp, stamp, pixels = next(frames)
            if timestamp < 0 or stamp < 0 or (previous_stamp is not None and
                    (stamp != previous_stamp + 1 or abs((timestamp - previous_time) / 1000 - 1000 / rate) > 5)):
                raise Vd2ProtocolError(f"DCAM frame cadence or stamp invalid at frame {index + 1}")
            if pixels.shape != (height, width) or pixels.dtype != np.dtype("<u2"):
                raise Vd2ProtocolError("DCAM frame dimensions or pixel type changed")
            stream.write(_native_header(width, height, count, timestamp / 1000, len(comment) if index == 0 else 0))
            if index == 0:
                stream.write(comment)
            # The native reader interprets 16-bit pixels as signed. Store raw
            # unsigned detector counts in its 32-bit format to preserve every value.
            if counts is None:
                counts = np.empty((height, width), dtype="<i4")
            np.copyto(counts, pixels)
            stream.write(memoryview(counts).cast("B"))
            previous_stamp, previous_time = stamp, timestamp
        stream.flush()
        os.fsync(stream.fileno())
    if count > 1:
        verify_frame_rate(path, count, rate)


def _sequence_frames(ccd, axes, checkpoint=lambda: None):
    width, height = len(axes[1][0]), len(axes[2])
    while True:
        # Only the consumer's pixel view owns the packet across a yield.
        yield _next_sequence_frame(ccd, width, height, checkpoint)


def _next_sequence_frame(ccd, width, height, checkpoint):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        checkpoint()
        encoding, raw = ccd.ReadSequenceFrame()
        if encoding != "vd2-frame-v1":
            raise Vd2ProtocolError("Unrecognized DCAM sequence encoding")
        if len(raw):
            if len(raw) != FRAME_METADATA_BYTES + width * height * 2:
                raise Vd2ProtocolError("Incomplete DCAM sequence frame")
            pixels = np.frombuffer(raw, dtype="<u2", offset=FRAME_METADATA_BYTES)
            return *struct.unpack_from("<qq", raw), pixels.reshape(height, width)
        sleep(.015)
    raise Vd2ProtocolError("No new synchronized DCAM frame in 5 seconds")


def _machine(configuration, axes):
    optics = configuration["optics"]
    camera = configuration["camera"]
    delays = configuration["delays"]
    exposure = f'{camera["exposure_ms"]:.9g} ms'
    values = {"time_range": configuration["time_range"], "streak_mode": "Operate",
              "gate_mode": "Normal", "mcp_gain": camera.get("mcp_gain", 0), "acquire_exposure_time": exposure,
              "analog_integration_count": 1, "delay_trigger_mode": "Internal",
              "delay_a": delays["a"], "delay_e": delays["e"],
              "wavelength_nm": optics["wavelength_nm"], "grating": optics["grating"]}
    return {"captured_at": datetime.now(timezone.utc).isoformat(), "readout_backend": "tango",
            "streak_control": {"connected": True, "application_running": True, "values": values},
            "direct_tango": configuration,
            "vd2_clock": {"trigger_source": configuration["dg_trigger_source"],
                          "ccd_trigger": configuration["ccd_trigger"],
                          "base_rate_hz": configuration.get("dg645_capture_settings", {}).get("base_rate_hz", configuration["rate_hz"]),
                          "nominal_capture_rate_hz": configuration["rate_hz"]},
            "time_calibration": {"id": axes[3]["id"], "source_sha256": axes[3]["source_sha256"]},
            "spectral_calibration": {"id": axes[1][1], "valid_columns": list(axes[1][2])}}


def _wait_ready(coordinator, phase, *, dark_checkout=False, checkpoint=lambda: None):
    deadline = monotonic() + 20
    expected = "live" if phase == "BRUIT" or dark_checkout else "measurement_ready"
    while monotonic() < deadline:
        checkpoint()
        state = json.loads(coordinator.GetState())
        if state["state"] != "RUNNING":
            raise Vd2ProtocolError(state["error"] or "Direct Tango sequence stopped")
        if state["phase"] == expected:
            return
        sleep(.15)
    raise Vd2ProtocolError("VD2 did not verify the synchronized trigger and warm-up")


def require_paired_operate(state):
    if state.get("camera_backend", "dcam") != "dcam":
        raise Vd2ProtocolError("Paired acquisition requires the DCAM server")
    if state.get("values", {}).get("streak_mode") != "Operate":
        raise Vd2ProtocolError("Select Operate in Hardware setup before starting 10 Hz measurement.")


def stop_live_for_paired(coordinator):
    state = json.loads(coordinator.GetState())
    if not state["prepared"] or state.get("dark_checkout"):
        raise Vd2ProtocolError("10 Hz measurement requires standard VD2 preparation")
    require_paired_operate(state)
    recording_time_profile(state["time_range"])
    if state["state"] == "RUNNING" and state["phase"] in {"live", "waiting_for_trigger"}:
        coordinator.StopLive()
        require_paired_operate(json.loads(coordinator.GetState()))
    elif state["state"] != "ON" or state["phase"] != "idle":
        raise Vd2ProtocolError("Stop the current VD2 operation before starting the 10 Hz measurement")


def record_direct_phase(request, coordinator, ccd, update, record, verify_bruit, *, flash_lamp=None):
    if not 1 <= request.frames_per_his <= 65535:
        raise Vd2ProtocolError("Direct recording accepts 1–65535 HIS frames")
    checkpoint = getattr(update, "checkpoint", lambda: None)
    checkpoint()
    destination = Path(request.his_path)
    staged = destination.with_name(f".vd2-direct-{uuid4().hex}.his")
    paired_dark = request.paired_dark_trigger is not None
    state = json.loads(coordinator.GetState())
    flash = uses_flash_lamp(state["time_range"])
    # On an accelerator-synchronized DS_VD2 the BRUIT hardware profile is
    # externally triggered with both shutters open, no burst and no warm-up.
    # Only the hardware profile is shared. The project keeps distinct phases.
    hardware_phase = "BRUIT" if request.fluorescence else request.phase
    if request.fluorescence:
        if (paired_dark or not state.get("prepared") or state.get("dark_checkout")
                or not state.get("accelerator_sync") or state.get("trigger_rate_hz") != 5
                or state.get("camera_backend") != "dcam"):
            raise Vd2ProtocolError("Fluorescence requires prepared VD2, DCAM and external ELYSE sync at 5 Hz")
        if not (flash_lamp and flash_lamp.target):
            raise Vd2ProtocolError("Cannot verify that the flash lamp is blocked")
    if request.park_lamp_for_bruit and (flash or not paired_dark):
        raise Vd2ProtocolError("The dark mirror preset requires continuous-lamp 10 Hz Bruit")
    if paired_dark and request.phase != "BRUIT":
        raise Vd2ProtocolError("Paired dark capture is only available for Bruit")
    if paired_dark:
        require_paired_operate(state)
    if (flash and request.phase == "BRUIT" and (paired_dark or state.get("accelerator_sync"))
            and not (flash_lamp and flash_lamp.target)):
        raise Vd2ProtocolError("Externally triggered flash-lamp Bruit requires the verified flash-lamp interlock")
    started = False
    try:
        try:
            with flash_lamp.recording() if (flash or request.fluorescence) and flash_lamp else nullcontext() as lamp:
                if request.fluorescence and (lamp is None or lamp.check(refresh=True).relay_requested is not False):
                    raise Vd2ProtocolError("Fluorescence requires verified flash lamp BLOCK")
                checkpoint()
                if paired_dark:
                    stop_live_for_paired(coordinator)
                    checkpoint()
                    started = True
                    response = coordinator.ArmPaired(request.paired_dark_trigger)
                else:
                    response = coordinator.StartPhase(hardware_phase)
                started = True
                configuration = json.loads(response)
                verify_planned_gain(configuration, request.expected_mcp_gain)
                verify_sample_reference(configuration, request)
                if request.fluorescence and (
                        configuration.get("phase") != "BRUIT" or configuration.get("dark_checkout")
                        or configuration.get("ccd_trigger") != "external" or configuration.get("rate_hz") != 5
                        or configuration.get("dg_trigger_source") != ACCELERATOR_TRIGGER_SOURCE):
                    raise Vd2ProtocolError("DG645 did not confirm external 5 Hz fluorescence timing")
                if uses_flash_lamp(configuration["time_range"]) != flash:
                    raise Vd2ProtocolError("The sweep changed lamp mode while preparing the recording")
                axes = recording_axes(configuration)
                verify_reference_calibration(axes, configuration, request.reference_calibration_key)
                machine = _machine(configuration, axes)
                if request.cherenkov:
                    machine["cherenkov"] = request.cherenkov
                machine["illumination_source"] = "none" if request.fluorescence else ("flash" if flash else "continuous")
                verify_bruit(machine)
                checkpoint()
                dark_checkout = configuration.get("dark_checkout", False)
                if lamp is not None and request.phase in {"BASE", "ABSORPTION"} and not dark_checkout:
                    lamp.enable()
                rate = configuration["rate_hz"]
                if paired_dark:
                    if rate != 10:
                        raise Vd2ProtocolError("10 Hz Bruit clock could not be verified")
                    if flash and (lamp is None or lamp.check(refresh=True).relay_requested):
                        raise Vd2ProtocolError("10 Hz Bruit flash-lamp block could not be verified")
                    read_configuration = coordinator.PairedConfiguration
                else:
                    _wait_ready(coordinator, hardware_phase, dark_checkout=dark_checkout, checkpoint=checkpoint)
                    read_configuration = coordinator.PhaseConfiguration
                record("acquiring", machine_before=machine)
                update(status="acquiring", capture_rate=rate, capture_started_at=datetime.now(timezone.utc).isoformat())
                trace_context = nullcontext((None, {}))
                if request.photodiode_mode == "auto" and request.phase in {"BASE", "ABSORPTION"}:
                    from vd2_phase_waveforms import phase_scope
                    trace_context = phase_scope(request, machine, flash and not dark_checkout and rate == 5, update)
                with trace_context as (track, trace_info):
                    checkpoint()
                    if paired_dark:
                        coordinator.FirePaired()
                        if json.loads(read_configuration()) != configuration:
                            raise Vd2ProtocolError("VD2 settings changed after arming 10 Hz Bruit")
                    else:
                        ccd.BufferSequence(request.frames_per_his)
                    frames = _sequence_frames(ccd, axes, checkpoint)
                    if lamp is not None:
                        frames = _check_lamp_frames(lamp, frames, require_block=request.fluorescence)
                    if paired_dark or request.fluorescence:
                        frames = _track_bruit_frames(frames, update)
                    _write_sequence(staged, request.frames_per_his, axes, track(frames) if track else frames, rate)
                if paired_dark or request.fluorescence:
                    update(status="saving", frames_recorded=request.frames_per_his)
                else:
                    update(status="saving")
                final_configuration = json.loads(read_configuration())
                if final_configuration != configuration:
                    raise Vd2ProtocolError("Optical, time or trigger settings changed during VD2 recording")
        finally:
            if started:
                if paired_dark:
                    coordinator.StopPaired()
                else:
                    coordinator.StopLive()
        publish_new(staged, destination)
        spectral_axis, spectral_id, coverage = axes[1]
        after = _machine(final_configuration, axes)
        if request.fluorescence:
            after["illumination_source"] = "none"
        return replace(request, spectral_axis_nm=spectral_axis, spectral_calibration_id=spectral_id,
                       spectral_valid_columns=coverage, direct_rate_hz=rate, **trace_info), after
    finally:
        staged.unlink(missing_ok=True)


def _check_lamp_frames(lamp, frames, *, require_block=False):
    for frame in frames:
        state = lamp.check()
        if require_block and state.relay_requested is not False:
            raise Vd2ProtocolError("Flash lamp BLOCK lost during fluorescence recording")
        yield frame


def _track_bruit_frames(frames, update):
    for completed, frame in enumerate(frames):
        update(frames_recorded=completed)
        yield frame
