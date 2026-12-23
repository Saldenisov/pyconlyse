"""End-to-end paired recording with a fake clock and numbered raw camera frames."""
import base64
from contextlib import contextmanager
from dataclasses import replace
import json
from threading import Event
from types import SimpleNamespace

from flask import Flask, jsonify
import h5py
import numpy as np
import pytest

from tests.web.test_pump_probe_vd2_api import vd2_api_module as api
from vd2_paired_acquisition import PairedAcquisition, PairedRequest
from vd2_paired_analysis import DetectorROI
from vd2_paired_kinetics import SpectralBand
from vd2_paired_spectral import METHOD as SPECTRAL_METHOD
from vd2_paired_storage import DarkReference
from vd2_measurement_protocol import PhaseRequest, Vd2ProtocolError
from vd2_paired_measurement import PairedMeasurement


ROI = DetectorROI(0, 1, 0, 0, 2, 1)
SETTINGS = {"time_range": "1 us", "streak_mode": "Operate", "gate_mode": "Normal",
            "mcp_gain": "20", "acquire_exposure_time": "10 ms", "live_exposure_time": "10 ms",
            "streak_shutter": "Open", "spectrograph_shutter": "Open"}


def test_paired_request_preserves_reference_and_diode_mode_without_mutating_input(tmp_path):
    from vd2_paired_request import PairedRequest as Request

    assert Request is PairedRequest
    band = dict(center_nm=600, half_width_nm=5, monitor_rows=30, monitor_start=4,
                delay_range=[-1, 3], precision_axis="both")
    payload = dict(output_root=str(tmp_path), sample_name="water", reuse_bruit="latest",
                   mode="precision", first_map_with_electrons=False, pair_limit=None,
                   target_mod=0.25, trigger_source="external_rising", roi=None,
                   method=SPECTRAL_METHOD, band=band, photodiode_mode="correct",
                   sample_description="reference", sam_surface_percent=5)
    request = Request.from_payload(payload, lambda root: root)
    assert request.band == SpectralBand(600, 5, 30, 4)
    assert request.precision_axis == "both" and request.delay_range == (-1.0, 3.0)
    assert request.photodiode_mode == "correct" and request.target_mod == 0.25
    assert request.sample_description == "reference" and request.sam_surface_percent == 5
    assert request.first_map_with_electrons is False and request.native_sequence is False
    assert band["delay_range"] == [-1, 3] and band["precision_axis"] == "both"


def test_spectral_pair_processing_requires_a_reference_band(tmp_path):
    payload = {"output_root": str(tmp_path), "sample_name": "sample", "reuse_bruit": "latest",
               "mode": "fixed", "first_map_with_electrons": True, "pair_limit": 20,
               "target_mod": None, "trigger_source": "external_rising", "roi": None,
               "method": SPECTRAL_METHOD, "band": None}
    with pytest.raises(ValueError, match="calibrated spectral band"):
        PairedRequest.from_payload(payload, lambda root: root)


def test_plans_require_actual_gain_even_when_expected_is_zero(tmp_path):
    from vd2_direct_recording import verify_planned_gain
    from vd2_paired_api import accelerator_trigger
    payload = dict(output_root=str(tmp_path), sample_name="water", reuse_bruit="latest", mode="fixed",
                   first_map_with_electrons=True, pair_limit=1, roi=None, expected_mcp_gain=0)
    plan = PairedRequest.from_payload(accelerator_trigger(payload), lambda root: root)
    assert plan.expected_mcp_gain == 0 and plan.photodiode_mode == "auto"
    assert accelerator_trigger(dict(payload, photodiode_mode="off"))["photodiode_mode"] == "off"
    verify_planned_gain({"camera":{"mcp_gain":0}}, 0)
    for bad in (None, 1, False, "0"):
        with pytest.raises(Vd2ProtocolError, match="II-Gain"):
            verify_planned_gain({"camera":{"mcp_gain":bad}}, 0)
    for bad in (-1, 64, 1.5, True):
        with pytest.raises(Vd2ProtocolError, match="II-Gain"):
            PairedRequest.from_payload(accelerator_trigger(dict(payload, expected_mcp_gain=bad)), lambda root: root)


def test_direct_50us_uses_its_native_time_axis_and_reference_identity(tmp_path):
    from utilities.dataio.hamamatsu_file_opener import HamamatsuFileOpener
    from vd2_direct_recording import _write_sequence, recording_axes, verify_reference_calibration, reference_calibration_key

    configuration = {
        "time_range": "50 us",
        "camera": {"model": "C13440-20CU", "serial": "303256", "roi": [352, 1632, 516, 1532, 2, 2]},
        "kymera_device": "kymera",
        "optics": {"grating": 1, "blaze_wavelength_nm": 300, "lines_per_mm": 150,
                   "exit_mirror": "Front", "focus_mirror": 315, "turret": 1,
                   "side_entry_iris": 50, "wavelength_nm": 400},
    }
    axes = recording_axes(configuration)
    _, spectral, delays, profile = axes
    assert profile["id"] == "vd2-c13440-303256-hpdta-50us-20261105"
    assert delays.shape == (508,)
    assert delays[[0, 30, -1]] == pytest.approx([0, 2.938921, 49.519047])
    key = reference_calibration_key(axes, configuration)
    verify_reference_calibration(axes, configuration, key)
    for channel in "ae":
        changed = {**configuration, "dg_delay_seconds": {channel: 0.1}}
        with pytest.raises(Vd2ProtocolError, match="calibration changed"):
            verify_reference_calibration(axes, changed, key)
    for channel in "bcdfgh":
        verify_reference_calibration(axes, {**configuration, "dg_delay_seconds": {channel: 0.1}}, key)
    shifted_spectrum = {**configuration, "optics": {**configuration["optics"], "wavelength_nm": 390}}
    with pytest.raises(Vd2ProtocolError, match="calibration changed"):
        verify_reference_calibration(recording_axes(shifted_spectrum), shifted_spectrum, key)

    path = tmp_path / "sequence.his"
    frame = np.zeros((len(delays), len(spectral[0])), dtype=np.uint16)
    _write_sequence(path, 2, axes, iter([(0, 0, frame), (100_000, 1, frame)]), 10)
    info = HamamatsuFileOpener().read_critical_info(path)
    assert info.scaling_yunit == "us"
    np.testing.assert_array_equal(info.timedelays, delays)

    shorter = {**configuration, "time_range": "1 us"}
    with pytest.raises(Vd2ProtocolError, match="calibration changed"):
        verify_reference_calibration(recording_axes(shorter), shorter, key)
    with pytest.raises(Vd2ProtocolError, match="No calibrated VD2 time axis for 5 ms"):
        recording_axes({**configuration, "time_range": "5 ms"})


def test_time_profiles_cover_every_configured_vd2_sweep():
    from DeviceServers.instruments.dg645.vd2_timing import CONFIG_PATH
    from vd2_direct_recording import recording_time_profile

    ranges = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))["timing_calibration"]["delay_e_by_time_range"]
    expected_units = {"ns": 0.001, "us": 1, "ms": 1000}
    for sweep in ranges:
        profile = recording_time_profile(sweep)
        magnitude, unit = sweep.split()
        nominal = float(magnitude) * expected_units[unit]
        axis = np.asarray(profile["values_us"], dtype="<f4")
        assert profile["unit"] == "us" and axis.shape == (508,)
        assert axis[0] == 0 and np.isfinite(axis).all() and np.all(np.diff(axis) > 0)
        assert axis[-1] == pytest.approx(nominal, rel=0.25)


@pytest.mark.parametrize("measured_columns,half_width,extrapolated,time_range,warmup_frames", [
    ((0, 6), 40., False, "1 us", 100),
    ((2, 4), 54., True, "5 us", 100),
    ((2, 4), 54., True, "50 us", 0),
])
def test_direct_fixed_count_records_resolved_band_in_h5(
    tmp_path, monkeypatch, measured_columns, half_width, extrapolated, time_range, warmup_frames
):
    import vd2_direct_recording
    from recording_metadata_recovery import reconcile_metadata
    from vd2_project_manifest import fingerprint
    from pathlib import Path
    from vd2_project_manifest import MANIFEST_NAME, SCHEMA, load_manifest, record_paired_project_run
    from DeviceServers.cameras.hamamatsu_streak import spectral_calibration

    wave, delays = np.linspace(490, 610, 7), np.linspace(0, 1, 36)
    configuration = json.dumps({"time_range": time_range, "camera": {"mcp_gain": 25}})
    operating_state = json.dumps({"time_range": time_range, "values": {"streak_mode": "Operate"}})
    coordinator = SimpleNamespace(
        set_timeout_millis=lambda _: None, GetState=lambda: operating_state, ArmPaired=lambda _: configuration,
        FirePaired=lambda: None, PairedConfiguration=lambda: configuration, StopPaired=lambda: None,
    )
    lamp_actions = []

    @contextmanager
    def flash_session(**_):
        lamp_actions.append("BLOCK")
        yield SimpleNamespace(enable=lambda: lamp_actions.append("ARM"), check=lambda **_: None)

    control = SimpleNamespace(VD2_COORDINATOR_DEVICE="coord", VD2_COORDINATOR_CCD="ccd",
                              DeviceProxy=lambda _: coordinator,
                              _flash_lamp=SimpleNamespace(recording=flash_session, warm_available=lambda: False))
    axes = ("", (tuple(wave), "mock", measured_columns), delays, {"id": "time-profile"})
    monkeypatch.setattr(vd2_direct_recording, "recording_axes", lambda _: axes)
    optics = {"grating": 3, "wavelength_nm": 500.0, "active_input_slit_um": None}
    camera = {"mcp_gain": 25, "streak_head_arm_readbacks": {"MCP": "MCP 0"}}
    monkeypatch.setattr(vd2_direct_recording, "_machine", lambda *_: {
        "readout_backend": "tango", "streak_control": {"values": {"mcp_gain": 25, "time_range": time_range}},
        "direct_tango": {"kymera_device": "mock-kymera", "optics": optics, "camera": camera},
    })
    monkeypatch.setattr(vd2_direct_recording, "_sequence_frames", lambda *_: (
        (100_000 * index, index, np.full((len(delays), len(wave)), 100, dtype=np.uint16))
        for index in range(104)
    ))
    monkeypatch.setattr(spectral_calibration, "load_spectral_calibration", lambda: {"id": "mock"})
    import vd2_waveforms
    connections = []
    def offline(*args, **kwargs):
        connections.append(1)
        raise TimeoutError("scope offline")
    monkeypatch.setattr(vd2_waveforms, "connect", offline)

    dark_path = tmp_path / "BRUIT.h5"
    with h5py.File(dark_path, "x") as h5:
        h5["raw_data"] = np.zeros((2, len(wave), len(delays)), dtype=np.uint16)
    dark = DarkReference("dark", {"h5": {"path": dark_path.name, **fingerprint(dark_path)}},
                         np.zeros((len(wave), len(delays))),
                         (), wave, delays, "us", "")
    manifest_path = tmp_path / MANIFEST_NAME
    manifest_path.write_text(json.dumps({"schema": SCHEMA, "version": 1, "project_id": "project",
                                         "samples": {}, "artifacts": {}}), encoding="utf-8")
    run = PairedAcquisition(dark_reader=lambda *_, **_options: dark, project_writer=record_paired_project_run)
    key = vd2_direct_recording.reference_calibration_key(axes, json.loads(configuration))
    request = PairedRequest(str(tmp_path), "sample", "latest", "fixed", True, 2, None, "external_rising", None,
                            band=SpectralBand(550., half_width, 4, monitor_start=1),
                            method=SPECTRAL_METHOD, guided=True, reference_calibration_key=key,
                            photodiode_mode="auto", expected_mcp_gain=25)
    run.start(control, request)
    run.wait(5)
    result = run.status()
    expected_band = {"center_nm": 550., "half_width_nm": half_width, "monitor_rows": 4, "monitor_start": 1}
    assert result["status"] == "completed", result["error"]
    assert result["pairs_recorded"] == 2 and result["band"] == expected_band
    assert result["warmup_frames_recorded"] == warmup_frames
    assert lamp_actions == (["BLOCK", "ARM"] if warmup_frames else [])
    assert result["h5_path"].endswith("sample.h5")
    assert reconcile_metadata(result["h5_path"])["state"] == "current"
    assert result["manifest_path"] == str(manifest_path)
    record = load_manifest(manifest_path)["samples"]["sample"]["paired_runs"][0]
    assert len(connections) == int(bool(warmup_frames))
    assert result["photodiode"]["status"] == ("unavailable" if warmup_frames else "not applicable")
    assert json.loads(Path(result["metadata_path"]).read_text())["photodiode"] == record["photodiode"]
    with h5py.File(result["h5_path"]) as file:
        assert "oscilloscope" not in file
        assert json.loads(file["metadata"].attrs["summary"])["photodiode"] == record["photodiode"]
        assert json.loads(file["metadata"].attrs["configuration"])["band"] == expected_band
        assert record["measurement_type"] == file["metadata"].attrs["measurement_type"] == "absorption"
        assert record["machine_before"] == json.loads(file["metadata"].attrs["machine_before"])
        assert record["machine_after"] == json.loads(file["metadata"].attrs["machine_after"])
        assert record["machine_after"]["direct_tango"]["camera"] == camera
        assert record["machine_before"]["direct_tango"]["optics"] == optics
        assert record["machine_before"]["direct_tango"]["camera"] == camera
        assert json.loads(file["metadata"].attrs["kymera_settings"]) == optics
        assert json.loads(file["metadata"].attrs["streak_camera_settings"]) == camera
        assert json.loads(file["metadata"].attrs["streak_control_values"])["mcp_gain"] == 25
        assert file["metadata"].attrs["kymera_device"] == "mock-kymera"
        assert file["metadata"].attrs["time_range"] == time_range
        reference = json.loads(file["metadata"].attrs["spectral_reference"])
        assert reference == record["spectral_reference"]
        assert (reference["start"], reference["stop"], reference["column_start"], reference["column_stop"]) == (1, 4, 1, 6)
        assert reference["wavelength_axis_extrapolated"] is extrapolated
    assert key != vd2_direct_recording.reference_calibration_key(axes, {"dg_delay_seconds": {"a": 0.1}})


@pytest.mark.parametrize("record_bruit,requires_light_block,park_mirror", [
    (True, False, False), (True, True, False), (False, True, False),
    (True, False, True), (False, False, True),
])
def test_guided_handoff_waits_for_confirmation_then_prompts_to_close(
    tmp_path, monkeypatch, record_bruit, requires_light_block, park_mirror
):
    import vd2_paired_measurement

    workflow = PairedMeasurement()
    request = PairedRequest(str(tmp_path), "sample", "latest", "fixed", True, 50, None, "external_rising", ROI)
    (tmp_path / "sample").mkdir()
    (tmp_path / "sample" / "existing.h5").write_bytes(b"untouched")
    dark_status, paired_status, paired_requests, stopped = {}, {"active": False}, [], []
    dark_requests = []

    def dark_request(phase, frames, root, name, *_):
        return PhaseRequest(phase, frames, root, name, str(tmp_path / name / "BRUIT.his"))

    def start_dark(plan):
        assert plan.paired_dark_trigger == 1
        assert plan.park_lamp_for_bruit is park_mirror
        assert plan.run_name in {"sample_1", "sample_2"}
        dark_requests.append(plan)
        return {"job_id": "dark"}

    def start_pairs(_api, plan):
        paired_requests.append(plan)
        paired_status.update(job_id="paired", active=True)
        return paired_status.copy()

    coordinator = SimpleNamespace(set_timeout_millis=lambda _: None, StopLive=lambda: stopped.append(True),
                                  GetState=lambda: json.dumps(
                                      {"state": "RUNNING", "phase": "live", "prepared": True, "time_range": "1 us",
                                       "values": {"streak_mode": "Operate"}}))
    control = SimpleNamespace(
        VD2_COORDINATOR_DEVICE="coordinator",
        DeviceProxy=lambda _: coordinator,
        _measurement_protocol=SimpleNamespace(
            status=lambda: dark_status, _build_request=dark_request, start_request=start_dark,
        ),
        _paired_acquisition=SimpleNamespace(status=lambda: paired_status, start=start_pairs),
        _phase_destinations=SimpleNamespace(
            review=lambda _: {"conflict": False, "choices": {"record": {"token": "fresh"}}},
            consume=lambda token, plan: plan if token == "fresh" else None,
        ),
    )
    monkeypatch.setattr(vd2_paired_measurement, "select_dark_artifact", lambda *_: {"id": "previous"})
    mirror_checks = []
    monkeypatch.setattr(vd2_paired_measurement, "require_continuous_mirror", lambda _: mirror_checks.append(True))
    def start():
        return workflow.start(control, request, 100, record_bruit, requires_light_block=requires_light_block,
                              park_lamp_for_bruit=park_mirror)

    started = start()
    job = started["job_id"]
    expect_operator = record_bruit and requires_light_block
    assert started["requires_light_block"] is expect_operator
    if expect_operator:
        assert started["status"] == "awaiting_bruit_block"
        assert not dark_requests and not (tmp_path / "sample_1").exists()
        with pytest.raises(Vd2ProtocolError, match="waiting for Faraday"):
            workflow.confirm(control, job)
        cancelled = workflow.acknowledge(job, "cancel")
        assert cancelled["status"] == "cancelled" and not cancelled["close_faraday"]
        assert not dark_requests and not (tmp_path / "sample_1").exists()
        started = start()
        with pytest.raises(Vd2ProtocolError, match="waiting for the light"):
            workflow.confirm_bruit_block(control, job)
        job = started["job_id"]
        recording = workflow.confirm_bruit_block(control, job)
        assert recording["job_id"] == job and recording["bruit_job_id"] == "dark"
        assert recording["status"] == "bruit" and recording["sample_name"] == "sample_1"
        with pytest.raises(Vd2ProtocolError, match="waiting for the light"):
            workflow.confirm_bruit_block(control, job)
    if record_bruit:
        if not expect_operator:
            assert started["status"] == "bruit" and started["sample_name"] == "sample_1"
            with pytest.raises(Vd2ProtocolError, match="waiting for the light"):
                workflow.confirm_bruit_block(control, job)
        assert len(dark_requests) == 1
        dark_status.update(job_id="dark", status="completed", capture_rate=10, artifact_id="fresh")
    else:
        assert started["sample_name"] == "sample_1"
        assert stopped == [True]
    assert workflow.status(dark_status, paired_status)["status"] == "awaiting_faraday"
    assert not paired_requests
    with pytest.raises(Vd2ProtocolError, match="waiting for Faraday"):
        workflow.confirm(control, "stale")
    if expect_operator:
        with pytest.raises(Vd2ProtocolError, match="Remove the physical light block"):
            workflow.confirm(control, job)
        assert not paired_requests
    workflow.confirm(control, job, light_restored=expect_operator)
    assert mirror_checks == ([True] if park_mirror and record_bruit else [])
    assert paired_requests == [replace(request, sample_name="sample_1", guided=True,
                                       reuse_bruit="fresh" if record_bruit else "latest")]
    paired_status.update(active=False, status="completed", h5_path="Absorption_Base.h5")
    final = workflow.status(dark_status, paired_status)
    assert final["close_faraday"] and final["h5_path"] == "Absorption_Base.h5"
    decision = workflow.acknowledge(job, "left_open")
    assert decision["faraday_disposition"] == "left_open" and not decision["close_faraday"]
    next_measurement = start()
    if expect_operator:
        next_measurement = workflow.confirm_bruit_block(control, next_measurement["job_id"])
    assert next_measurement["sample_name"] == "sample_2"
    assert (tmp_path / "sample" / "existing.h5").read_bytes() == b"untouched"


def test_guided_bruit_requires_an_explicit_light_block_confirmation(monkeypatch):
    app = Flask(__name__)
    app.register_blueprint(api.pump_probe_vd2_api)
    calls = []
    monkeypatch.setattr(api, "authorization_required", lambda: False)
    monkeypatch.setattr(api, "_paired_measurement", SimpleNamespace(
        confirm_bruit_block=lambda _, job_id: calls.append(job_id) or {"status": "bruit"}
    ))
    client = app.test_client()
    path = "/api/pump-probe-vd2/paired/measurement/bruit"
    for payload in ({"job_id": "test"}, {"job_id": "test", "light_blocked": False}):
        response = client.post(path, json=payload)
        assert response.status_code == 409
        assert "Physically block the light" in response.json["error"]
    assert not calls
    response = client.post(path, json={"job_id": "test", "light_blocked": True})
    assert response.status_code == 202
    assert calls == ["test"]


@pytest.fixture
def rig(tmp_path):
    events = []
    source = {"id": "dark", "h5": {"path": "BRUIT.h5"}, "machine_before": {"streak_control": {"values": SETTINGS}}}
    dark = DarkReference("dark", source, np.full((2, 1), 10.), (np.full((2, 1), 10.),) * 4,
                         np.array([500, 600]), np.array([0]), "ns", "")
    control = SimpleNamespace(_machine_snapshot=lambda camera: {"streak_control": {"values": SETTINGS}},
                              equivalent=api.equivalent, _remoteex_readback=lambda *args: "0",
                              _assert_preparation_idle=lambda *args, **kwargs: None)

    @contextmanager
    def clock(_api, camera, trigger, stop, arm):
        events.append(("warm", trigger))
        arm()
        try:
            yield True
        finally:
            events.append("pulses-paused")

    run = PairedAcquisition(clock=clock, dark_reader=lambda *args: dark, project_writer=lambda *args: 'manifest')
    request = PairedRequest(str(tmp_path), "sample", "latest", "fixed", True, 3, None, "external_rising", ROI)
    return run, request, control, events


class Camera:
    def __init__(self, events, *, gap=None, no_light=False, pause_at=None):
        self.events, self.gap, self.no_light, self.pause_at = events, gap, no_light, pause_at
        self.blocked = Event()
        self.index = 0

    def set_timeout_millis(self, _):
        pass

    def command_query(self, command):
        return command

    def command_inout(self, command, arg=None):
        if command != "ReadPairedLiveFrame":
            self.events.append(command)
            return None
        index = self.index
        if index == self.pause_at:
            self.blocked.set()
            return ""
        self.index += 1
        assert arg == (-1 if index == 0 else 100 + index)
        frame = (90, 105) if index % 2 == 0 else (110, 85)
        if self.no_light:
            frame = (10, 10)
        pixels = np.array(frame, dtype="<u2")
        return json.dumps({"width": 2, "height": 1, "bytes_per_pixel": 2, "sequence": 100 + index,
                           "timestamp_ms": 1000 + 100 * (index + int(index == self.gap)),
                           "pixels_b64": base64.b64encode(pixels.tobytes()).decode()})


@pytest.mark.parametrize(("first", "pairs"), [(True, 200), (False, 3)])
def test_fixed_pairs_keep_native_raw_and_operator_phase(rig, first, pairs):
    run, request, control, events = rig
    camera = Camera(events)
    control._proxy = lambda: camera
    run.start(control, replace(request, first_map_with_electrons=first, pair_limit=pairs))
    run.wait(5)
    result = run.status()
    assert result["stop_reason"] == "pair_count_reached" and result["frames_recorded"] == 2 * pairs
    assert events == [("warm", 1), "StartPairedLive", "pulses-paused", "StopPairedLive"]
    with h5py.File(result["h5_path"]) as file:
        assert file["metadata/committed_pairs"][()] == pairs
        np.testing.assert_array_equal(file["camera_sequence"][:], np.arange(100, 100 + 2 * pairs))
        np.testing.assert_array_equal(file["beam_on"][:], [int(first), int(not first)] * pairs)
        np.testing.assert_array_equal(file["raw_data"][0, :, 0], [90, 105])
        np.testing.assert_allclose(file["paired_od"][:, 0],
                                   np.log10([100 / 80, 75 / 95]) * (1 if first else -1))
        assert file["metadata"].attrs["status"] == "completed"
        assert file["metadata"].attrs["measurement_type"] == "absorption"


def test_precision_stops_after_enough_completed_blocks(rig):
    run, request, control, events = rig
    camera = Camera(events)
    control._proxy = lambda: camera
    run.start(control, replace(request, mode="precision", target_mod=2., pair_limit=250))
    run.wait(10)
    result = run.status()
    assert result["stop_reason"] == "precision_reached"
    assert result["pairs_recorded"] == 180
    assert result["error_mod"] == pytest.approx(0., abs=1e-10)
    assert camera.index == 360


def test_invalid_dark_corrected_roi_cannot_trigger_automatic_success(rig):
    run, request, control, events = rig
    control._proxy = lambda: Camera(events, no_light=True)
    run.start(control, replace(request, mode="precision", target_mod=2., pair_limit=4))
    run.wait(5)
    result = run.status()
    assert result["stop_reason"] == "pair_limit" and result["error_mod"] is None
    with h5py.File(result["h5_path"]) as file:
        assert np.isnan(file["paired_od"][:]).all()


def test_gap_pauses_clock_and_saves_unclassified_frame(rig):
    run, request, control, events = rig
    control._proxy = lambda: Camera(events, gap=2)
    run.start(control, request)
    run.wait(5)
    result = run.status()
    assert result["status"] == "failed" and result["pairs_recorded"] == 1
    assert "confirm the first frame" in result["error"]
    assert events[-2:] == ["pulses-paused", "StopPairedLive"]
    with h5py.File(result["h5_path"]) as file:
        np.testing.assert_array_equal(file["beam_on"][:], [1, 0, -1])
        assert file["raw_data"].shape[0] == 3
        assert file["metadata/committed_pairs"][()] == 1


def test_manual_stop_and_target_change_while_the_camera_is_waiting(rig):
    run, request, control, events = rig
    camera = Camera(events, pause_at=3)
    control._proxy = lambda: camera
    state = run.start(control, replace(request, mode="precision", target_mod=2., pair_limit=250))
    assert camera.blocked.wait(5)
    assert run.set_target(state["job_id"], 1.)["target_mod"] == 1.
    run.stop(state["job_id"])
    run.wait(5)
    result = run.status()
    assert (result["status"], result["frames_recorded"], result["pairs_recorded"]) == ("stopped", 3, 1)
    with h5py.File(result["h5_path"]) as file:
        assert file["raw_data"].shape[0] == 3
        assert json.loads(file["metadata"].attrs["summary"])["target_mod"] == 1.


def test_paired_http_authorizes_before_start_and_locks_legacy_control(monkeypatch, rig):
    run, request, _, _ = rig
    monkeypatch.setattr(api, "VD2_CAMERA_ONLY", True)
    monkeypatch.setattr(api, "_paired_acquisition", run)
    monkeypatch.setattr(api, "_approval_or_response", lambda *args: (jsonify(success=False), 428))
    monkeypatch.setattr(run, "start", lambda *args: pytest.fail("Unapproved hardware run"))
    from treatment_api import __dict__ as treatment_globals
    monkeypatch.setitem(treatment_globals, "_ensure_within_allowed_root", lambda root: root)
    app = Flask(__name__)
    app.register_blueprint(api.pump_probe_vd2_api)
    client = app.test_client()
    payload = {"output_root": request.output_root, "sample_name": "sample", "reuse_bruit": "latest",
               "mode": "fixed", "first_map_with_electrons": False, "pair_limit": 4, "target_mod": None,
               "trigger_source": "external_rising", "roi": None}
    assert client.post("/api/pump-probe-vd2/paired/start", json=payload).status_code == 428
    run._update(active=True, status="acquiring")
    assert client.post("/api/pump-probe-vd2/command/StartLive", json={}).status_code == 409
    state = client.get("/api/pump-probe-vd2/protocol/state").json
    assert state["acquisition_active"] and state["paired_available"]


def test_legacy_camera_server_is_rejected_before_warmup(rig):
    run, request, control, events = rig
    camera = Camera(events)

    def missing(command):
        raise RuntimeError("API_CommandNotFound")

    camera.command_query = missing
    control._proxy = lambda: camera
    run.start(control, request)
    run.wait(5)
    assert run.status()["status"] == "failed"
    assert "Paired camera command unavailable before warm-up" in run.status()["error"]
    assert events == []


def test_real_bruit_and_paired_history_round_trip(rig, tmp_path):
    from vd2_paired_storage import load_dark_reference
    from vd2_project_manifest import MANIFEST_NAME, SCHEMA, fingerprint, inspect_project, record_paired_project_run

    run, request, control, events = rig
    bruit = tmp_path / "BRUIT.h5"
    with h5py.File(bruit, "w") as file:
        file.create_dataset("raw_data", data=np.full((8, 2, 1), 10, dtype=np.uint16))
        file.create_dataset("wavelengths", data=[500., 600.])
        file.create_dataset("timedelays", data=[0.])
        file.create_group("metadata").attrs["time_scale"] = "ns"
    manifest = tmp_path / MANIFEST_NAME
    manifest.write_text(json.dumps({
        "schema": SCHEMA, "version": 1, "project_id": "project",
        "samples": {"noise": {"name": "noise", "folder": "noise", "phases": {"BRUIT": "dark"}}},
        "artifacts": {"dark": {"id": "dark", "sample": "noise", "phase": "BRUIT",
                               "status": "completed", "completed_at": "2026-11-10T10:00:00Z",
                               "h5": {"path": bruit.name, **fingerprint(bruit)},
                               "machine_before": {"streak_control": {"values": SETTINGS}}}},
    }), encoding="utf-8")
    run._dark_reader = load_dark_reference
    run._project_writer = record_paired_project_run
    control._proxy = lambda: Camera(events)
    run.start(control, request)
    run.wait(5)
    status = run.status()
    assert status["manifest_path"] == str(manifest)
    sample = next(item for item in inspect_project(manifest)["samples"] if item["name"] == "sample")
    recorded = sample["paired_runs"][0]
    assert recorded["pairs_recorded"] == 3 and recorded["bruit_artifact_id"] == "dark"
    with h5py.File(status["h5_path"]) as file:
        assert recorded["machine_before"] == json.loads(file["metadata"].attrs["machine_before"])
    assert recorded["h5"]["sha256"] == fingerprint(status["h5_path"])["sha256"]

def test_native_sequence_records_exact_pairs_and_saves_after_burst_off(rig):
    import struct
    from pathlib import Path
    run, request, control, events = rig

    class NativeCamera(Camera):
        loops = "10"

        def write_attribute(self, name, value):
            assert name == "sequence_loops"
            self.loops = value
            self.events.append((name, value))

        def command_inout(self, command, arg=None):
            self.events.append(command)
            if command == "SaveCurrentSequence":
                header = bytearray(64)
                header[:2] = b"IM"
                comment = (
                    b'ScalingXType=1,ScalingXScale=1,ScalingXUnit="",ScalingXScalingFile="Other",'
                    b'ScalingYType=2,ScalingYScale=1,ScalingYUnit="ns",'
                    b'ScalingYScalingFile="#%07d,0001"'
                )
                comment = comment % (64 + len(comment % (0,))) + struct.pack("<f", 3.5)
                struct.pack_into("<HHH", header, 2, len(comment), 2, 1)
                struct.pack_into("<HH", header, 12, 2, int(self.loops))
                with Path(arg).open("wb") as stream:
                    for i in range(int(self.loops)):
                        struct.pack_into("<d", header, 22, 100.0 * i)
                        struct.pack_into("<H", header, 2, len(comment) if not i else 0)
                        stream.write(header)
                        if not i:
                            stream.write(comment)
                        stream.write(np.asarray([90, 95] if i % 2 == 0 else [110, 105], dtype="<u2").tobytes())

    camera = NativeCamera(events)
    control._proxy = lambda: camera
    control._remoteex_readback = lambda _, query: {
        "SeqParamGet(NoOfLoops)": camera.loops, "AsyncCommandStatus()": "0,0,0",
    }[query]
    run.start(control, replace(request, native_sequence=True))
    run.wait(5)
    result = run.status()
    assert (result["status"], result["pairs_recorded"]) == ("completed", 3), result["error"]
    assert events == [("sequence_loops", "6"), ("warm", 1), "StartSequence",
                      "pulses-paused", "SaveCurrentSequence", ("sequence_loops", "10")]
    with h5py.File(result["h5_path"]) as file:
        np.testing.assert_array_equal(file["camera_timestamp_ms"][:], np.arange(6) * 100)
        np.testing.assert_array_equal(file["beam_on"][:], [1, 0] * 3)


def test_missing_bruit_requests_a_reference_without_arming_dg645(rig):
    from vd2_paired_storage import BruitRequired
    run, request, control, events = rig
    control._proxy = lambda: Camera(events)

    def missing(*args):
        raise BruitRequired("Record a new Bruit")

    run._dark_reader = missing
    run.start(control, replace(request, native_sequence=True))
    run.wait(5)
    assert run.status()["status"] == "bruit_required"
    assert not run.status()["active"] and not events

@pytest.mark.parametrize("reuse, gain", [("a" * 32, None), ("latest", 0), ("latest", 10)])
def test_guided_plan_pins_matching_bruit(tmp_path, monkeypatch, reuse, gain):
    import vd2_paired_measurement as module

    ref = "a" * 32
    chosen, started = [], []
    def select(root, name, source, *, compatible=None):
        chosen.append(source)
        if gain is not None:
            def artifact(value):
                return {"machine_before": {"streak_control": {"values": {"mcp_gain": value}}}}
            assert compatible(artifact(gain))
            assert not compatible(artifact(10 - gain))
            assert not compatible(dict(artifact(gain), measurement_type="fluorescence"))
        return {"id": ref}

    monkeypatch.setattr(module, "select_dark_artifact", select)
    monkeypatch.setattr(module, "stop_live_for_paired", lambda coordinator: None)
    api = SimpleNamespace(
        VD2_COORDINATOR_DEVICE="controller",
        DeviceProxy=lambda _: SimpleNamespace(set_timeout_millis=lambda _: None),
        _measurement_protocol=SimpleNamespace(status=lambda: {}),
        _paired_acquisition=SimpleNamespace(status=lambda: {"active": False},
                                            start=lambda _, req: started.append(req) or {"job_id": "new"}),
    )
    plan = PairedRequest(str(tmp_path), "sample", reuse, "fixed", True, 50, None, "external_rising", ROI,
                         expected_mcp_gain=gain)
    flow = PairedMeasurement()
    job = flow.start(api, plan, None, False)
    assert job["bruit_artifact_id"] == ref
    flow.confirm(api, job["job_id"])
    assert chosen == [reuse]
    assert started[0].reuse_bruit == ref


def test_raw_detector_layout_survives_his_and_paired_h5(tmp_path):
    import hashlib
    import struct
    from vd2_direct_recording import _write_sequence
    from vd2_paired_storage import PairedRecording

    wave = np.array([400, 410, 420], dtype="<f4")
    time = np.array([-1, 0], dtype="<f4")
    axes = ("", (wave, "fixture", (0, 2)), time, {"original_first_us": 0, "id": "test"})
    image = np.array([[0, 65535, 32767], [32768, 65534, 1234]], dtype="<u2")
    frames = [image, image[::-1, ::-1]]
    path = tmp_path / "test.his"
    _write_sequence(path, 2, axes, iter([(0, 7, frames[0]), (100000, 8, frames[1])]), 10)
    with path.open("rb") as source:
        for index, frame in enumerate(frames):
            header = source.read(64)
            assert struct.unpack_from("<d", header, 22)[0] == index * 100
            source.read(struct.unpack_from("<H", header, 2)[0])
            assert source.read(24) == frame.astype("<i4").tobytes()
        assert not source.read(1)

    sample = tmp_path / "sample"
    sample.mkdir()
    dark = DarkReference("dark", {"h5": {"path": "dark.h5"}}, np.zeros((3, 2)), (), wave, time, "us", "")
    target = sample / "test.h5"
    recording = PairedRecording(target, dark, {}, {})
    try:
        for i, frame in enumerate(frames):
            recording.append(frame.T, 7 + i, 100 * i, 1 - i)
        recording.commit_pair()
    finally:
        recording.file.close()
    with h5py.File(target, "r") as saved:
        assert saved["metadata/committed_pairs"][()] == 1
        for i, frame in enumerate(frames):
            np.testing.assert_array_equal(saved["raw_data"][i], frame.T)
            assert saved["raw_sha256"][i] == hashlib.sha256(frame.T.tobytes()).hexdigest().encode("ascii")
