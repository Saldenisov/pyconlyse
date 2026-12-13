"""VD2 phase orchestration with synthetic data and fake hardware collaborators."""

import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call

import pytest


@pytest.fixture
def protocol_module(monkeypatch):
    from web.backend import vd2_measurement_protocol

    audit = ModuleType("audit_log")
    audit.capture_background_activity = Mock(return_value=None)
    monkeypatch.setitem(sys.modules, "audit_log", audit)
    return vd2_measurement_protocol


@pytest.fixture
def request_args():
    return {
        "phase": "BASE",
        "frames_per_his": 8,
        "output_root": r"C:\offline-vd2",
        "run_name": "sample",
    }


@pytest.mark.parametrize("capacity", [False, 0, 1.5])
def test_processing_queue_requires_positive_integer_capacity(protocol_module, capacity):
    factory = Mock()

    with pytest.raises(ValueError, match="Processing queue capacity must be a positive integer"):
        protocol_module.Vd2MeasurementProtocol(factory, max_pending_processing=capacity)

    factory.assert_not_called()


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"phase": "UNKNOWN"}, "Unsupported VD2 phase"),
        ({"frames_per_his": "eight"}, "HIS frames must be an integer"),
        ({"frames_per_his": 100001}, "HIS frames must be between 1 and 100000"),
        ({"sample_description": "x" * 4001}, "Sample description must be at most 4000"),
        ({"output_root": "relative"}, "Output folder must be an absolute Windows path"),
    ],
    ids=["unknown-phase", "unparseable-frames", "too-many-frames", "description-limit", "relative-root"],
)
def test_invalid_request_never_reserves_camera(
    protocol_module, request_args, overrides, error
):
    proxy = Mock()
    preflight = Mock()
    protocol = protocol_module.Vd2MeasurementProtocol(proxy, artifact_preflight=preflight)

    with pytest.raises(protocol_module.Vd2ProtocolError, match=error):
        protocol.start(**{**request_args, **overrides})

    assert protocol.status()["status"] == "idle"
    preflight.assert_not_called()
    proxy.assert_not_called()


def test_start_request_rejects_unvalidated_mapping(protocol_module, request_args):
    protocol = protocol_module.Vd2MeasurementProtocol(Mock())

    with pytest.raises(protocol_module.Vd2ProtocolError, match="validated VD2 phase request"):
        protocol.start_request(request_args)

    assert protocol.status()["acquisition_active"] is False


def test_preflight_and_camera_ownership_reject_overlapping_start(
    protocol_module, request_args
):
    preflight_entered = Event()
    preflight_release = Event()
    capture_entered = Event()
    capture_release = Event()

    def preflight(_request):
        preflight_entered.set()
        assert preflight_release.wait(timeout=10)

    def record(request, _update, _journal, _verify_bruit):
        capture_entered.set()
        assert capture_release.wait(timeout=10)
        return request, {}

    protocol = protocol_module.Vd2MeasurementProtocol(
        Mock(), artifact_preflight=preflight, direct_recording=record
    )

    with ThreadPoolExecutor(max_workers=1) as executor:
        starting = executor.submit(protocol.start, **request_args)
        try:
            assert preflight_entered.wait(timeout=10)
            assert protocol.status()["status"] == "preparing"
            with pytest.raises(protocol_module.Vd2ProtocolError, match="already starting"):
                protocol.start(**{**request_args, "run_name": "another"})

            preflight_release.set()
            accepted = starting.result(timeout=10)
            assert capture_entered.wait(timeout=10)
            with pytest.raises(protocol_module.Vd2ProtocolError, match="already running"):
                protocol.start(**{**request_args, "run_name": "another"})

            protocol.wait(timeout=0)
            assert protocol.status()["acquisition_active"] is True
            assert protocol.status()["job_id"] == accepted["job_id"]
        finally:
            preflight_release.set()
            capture_release.set()
            protocol.wait(timeout=10)

    assert protocol.status()["status"] == "completed"
    assert protocol.status()["acquisition_active"] is False


@pytest.fixture
def legacy_proxy():
    attributes = {"connected": True, "application_running": True}
    proxy = Mock()
    proxy.read_attribute.side_effect = lambda name: SimpleNamespace(value=attributes[name])
    return proxy, attributes


@pytest.mark.parametrize(
    ("attribute", "error"),
    [
        ("connected", "Hamamatsu Tango device is not connected"),
        ("application_running", "HPD-TA is not running"),
    ],
)
def test_legacy_recording_stops_before_writes_when_camera_is_unavailable(
    protocol_module, request_args, legacy_proxy, attribute, error
):
    proxy, attributes = legacy_proxy
    attributes[attribute] = False
    protocol = protocol_module.Vd2MeasurementProtocol(lambda: proxy)

    protocol.start(**request_args)
    protocol.wait(timeout=10)

    status = protocol.status()
    assert status["status"] == "failed"
    assert status["error"] == error
    assert status["acquisition_active"] is False
    proxy.write_attribute.assert_not_called()
    proxy.command_inout.assert_not_called()


def test_legacy_capture_uses_internal_trigger_readback_and_passes_calibration_to_worker(
    protocol_module, request_args, legacy_proxy
):
    proxy, _ = legacy_proxy
    before = {
        "devices": {
            "manip/sync/DG645": {
                "values": {"trigger_source": 0, "burst_enabled": 0, "trigger_rate_hz": 5}
            }
        }
    }
    after = {"controller": "idle"}
    snapshot = Mock(side_effect=[before, after])
    idle = Mock()
    validator = Mock(return_value=((450.0, 456.0), "optics-42", (0, 1)))
    converted = Mock(return_value={"frame_count": 8})
    protocol = protocol_module.Vd2MeasurementProtocol(
        lambda: proxy,
        snapshot_reader=snapshot,
        wait_for_idle=idle,
        capture_validator=validator,
        sequence_processor=converted,
    )

    accepted = protocol.start(**request_args)
    protocol.wait(timeout=10)

    status = protocol.status()
    assert status["status"] == "completed"
    assert status["frame_count"] == 8
    assert status["capture_rate"] == 5
    proxy.write_attribute.assert_called_once_with("sequence_loops", "8")
    assert proxy.command_inout.call_args_list == [
        call("StartSequence"),
        call("SaveCurrentSequence", accepted["his_path"]),
    ]
    idle.assert_called_once_with(proxy)
    original, recorded_before, clock_rate, recorded_after = validator.call_args.args
    assert recorded_before is before
    assert clock_rate is None
    assert recorded_after is after
    assert original.spectral_calibration_id is None
    calibrated = converted.call_args.args[0]
    assert calibrated.his_path == original.his_path
    assert calibrated.spectral_axis_nm == (450.0, 456.0)
    assert calibrated.spectral_calibration_id == "optics-42"
    assert calibrated.spectral_valid_columns == (0, 1)


def test_failed_capture_thread_start_records_failure_and_releases_camera(
    protocol_module, request_args, monkeypatch, legacy_proxy
):
    proxy, _ = legacy_proxy
    protocol = protocol_module.Vd2MeasurementProtocol(lambda: proxy)
    broken_thread = SimpleNamespace(start=Mock(side_effect=RuntimeError("thread unavailable")))

    with monkeypatch.context() as patch:
        patch.setattr(protocol_module, "threading", SimpleNamespace(Thread=Mock(return_value=broken_thread)))
        with pytest.raises(RuntimeError, match="thread unavailable"):
            protocol.start(**request_args)

    status = protocol.status()
    assert status["status"] == "failed"
    assert status["error"] == "thread unavailable"
    assert status["completed_at"]
    assert status["acquisition_active"] is False
    proxy.command_inout.assert_not_called()

    protocol.start(**request_args)
    protocol.wait(timeout=10)

    assert protocol.status()["status"] == "completed"


def test_direct_processing_uses_trusted_bruit_and_reports_postprocessing_outcomes(
    protocol_module, request_args
):
    audit_finished = Event()
    audit = Mock(side_effect=lambda *_args: audit_finished.set())
    sys.modules["audit_log"].capture_background_activity.return_value = audit
    machine = {"sequence": "synthetic"}
    journal = Mock()
    journal.prepare.return_value = {
        "artifact_id": "synthetic-artifact",
        "bruit_reference": "verified-bruit",
        "manifest_path": "synthetic-manifest.json",
    }
    journal.record_retention.side_effect = OSError("manifest read-only")

    def record(request, update, record_artifact, verify_bruit):
        verify_bruit(machine)
        update(status="acquiring")
        record_artifact("acquiring", machine_before=machine)
        return request, machine

    def convert(request, progress):
        assert request.reuse_bruit == "latest"
        progress(65)
        return {"frame_count": 8, "h5_path": "synthetic.h5"}

    def auto_treatment(_path, _sample, progress):
        progress(treatment_status="completed")

    proxy = Mock()
    treatment = Mock(side_effect=auto_treatment)
    point_recorder = Mock(side_effect=OSError("return point unavailable"))
    finalizer = Mock(return_value={"lossless_verified": True, "source_his_retained": False})
    protocol = protocol_module.Vd2MeasurementProtocol(
        proxy,
        direct_recording=record,
        artifact_journal=journal,
        processing_worker=convert,
        artifact_finalizer=finalizer,
        point_recorder=point_recorder,
        auto_treatment=treatment,
    )

    accepted = protocol.start(**request_args)
    protocol.wait(timeout=10)
    assert audit_finished.wait(timeout=10)

    status = protocol.status()
    assert status["status"] == "completed"
    assert status["frame_count"] == 8
    assert status["process_percent"] == 65
    assert status["lossless_verified"] is True
    assert status["source_his_retained"] is False
    assert status["cleanup_warning"].endswith("manifest read-only")
    assert status["recovery_warning"].endswith("return point unavailable")
    assert status["treatment_status"] == "completed"
    verified_request, verified_machine = journal.verify_bruit_settings.call_args.args
    assert verified_request.reuse_bruit == "verified-bruit"
    assert verified_request.his_path == accepted["his_path"]
    assert verified_machine is machine
    assert [entry.args[2] for entry in journal.record.call_args_list] == [
        "acquiring", "saved", "processing", "completed",
    ]
    assert treatment.call_args.args[:2] == ("synthetic-manifest.json", "sample")
    point_recorder.assert_called_once()
    audit.assert_called_once()
    assert audit.call_args.args[0] == "VD2 acquisition"
    assert audit.call_args.args[1]["job_id"] == accepted["job_id"]
    assert audit.call_args.args[1]["treatment_status"] == "completed"
    proxy.assert_not_called()


def test_finalizer_failure_retains_source_status_and_reports_journal_failure(
    protocol_module, request_args
):
    journal = Mock()
    journal.prepare.return_value = {"artifact_id": "synthetic-artifact"}

    def record_artifact(_request, _artifact_id, status, **_details):
        if status == "failed":
            raise OSError("manifest update refused")

    journal.record.side_effect = record_artifact
    finalizer = Mock(side_effect=OSError("verification failed"))
    protocol = protocol_module.Vd2MeasurementProtocol(
        Mock(),
        direct_recording=lambda request, *_hooks: (request, {}),
        artifact_journal=journal,
        sequence_processor=Mock(return_value={"frame_count": 8}),
        artifact_finalizer=finalizer,
    )

    protocol.start(**request_args)
    protocol.wait(timeout=10)

    status = protocol.status()
    assert status["status"] == "failed"
    assert status["error"] == "verification failed; manifest write failed: manifest update refused"
    assert status["lossless_verified"] is False
    assert status["source_his_retained"] is True
    assert status["source_his_cleanup_pending"] is False
    assert status["acquisition_active"] is False
    journal.record_retention.assert_not_called()


def test_completed_job_history_keeps_latest_thirty_two_results(protocol_module, request_args):
    protocol = protocol_module.Vd2MeasurementProtocol(
        Mock(), direct_recording=lambda request, *_hooks: (request, {})
    )
    identities = []
    for index in range(34):
        started = protocol.start(**{**request_args, "run_name": f"sample-{index}"})
        protocol.wait(timeout=10)
        assert protocol.status()["status"] == "completed"
        identities.append(started["job_id"])

    status = protocol.status()
    assert status["job_id"] == identities[-1]
    assert [job["job_id"] for job in status["processing_jobs"]] == identities[-32:]


def test_failed_processing_thread_start_does_not_convert_stale_job_on_retry(
    protocol_module, request_args, monkeypatch
):
    thread_type = protocol_module.threading.Thread
    failed_launch = Event()

    def thread_factory(*args, **kwargs):
        if kwargs["name"] == "vd2-h5-conversion" and not failed_launch.is_set():
            failed_launch.set()
            return SimpleNamespace(
                start=Mock(side_effect=RuntimeError("conversion thread unavailable")),
                is_alive=Mock(return_value=False),
            )
        return thread_type(*args, **kwargs)

    convert = Mock(return_value={"frame_count": 8})
    protocol = protocol_module.Vd2MeasurementProtocol(
        Mock(),
        direct_recording=lambda request, *_hooks: (request, {}),
        sequence_processor=convert,
    )
    monkeypatch.setattr(protocol_module, "threading", SimpleNamespace(Thread=thread_factory))
    original = protocol.start(**request_args)
    protocol.wait(timeout=10)

    failure = protocol.status()
    assert failure["status"] == "failed"
    assert failure["error"] == "conversion thread unavailable"
    assert failure["acquisition_active"] is False
    convert.assert_not_called()

    retry = protocol.start(**{**request_args, "run_name": "retry-sample"})
    protocol.wait(timeout=10)

    result = protocol.status()
    assert result["status"] == "completed"
    assert result["job_id"] == retry["job_id"]
    assert result["frame_count"] == 8
    convert.assert_called_once()
    assert convert.call_args.args[0].run_name == "retry-sample"
    by_id = {job["job_id"]: job for job in result["processing_jobs"]}
    assert by_id[original["job_id"]]["status"] == "failed"
