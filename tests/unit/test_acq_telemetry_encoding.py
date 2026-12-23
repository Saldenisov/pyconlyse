"""Offline publication checks. No transport worker, listener or NI backend."""

import json
from unittest.mock import patch

import pytest

from legacy.xp_acq_control.elyse_agent import dual_mode_telemetry as dual
from legacy.xp_acq_control.elyse_agent import labview_telemetry, native_telemetry as native
from legacy.xp_acq_control.elyse_agent.acquisition_control_runtime import AcquisitionControlRuntime
from legacy.xp_acq_control.elyse_agent.errors import CommandError
from tests.unit.test_acq_dual_mode_telemetry import xml
from tests.unit.test_acq_standard_telemetry import KEY


@pytest.fixture
def runtime(monkeypatch):
    # This fixture also works without installed XP data files.
    descriptors = {
        name: dict(type="LvVariant", name=name, contained_type=None)
        for name in native.BANKS
    }
    monkeypatch.setattr(native, "_SCHEMA", descriptors)
    identity = dict(runtime_protocol_version=2, session_id="a" * 32, build_id="b" * 64)
    return AcquisitionControlRuntime(lambda: pytest.fail("unexpected NI owner"), identity=identity)


@pytest.mark.parametrize(
    "publisher_type,state,site",
    [
        (native.StandardTelemetryPublisher, "FAULT", "python_ni_owner_standard_27_banks"),
        (dual.DualModeTelemetryPublisher, "FAULT", dual.NATIVE_SITE),
        (dual.DualModeTelemetryPublisher, "IDLE", dual.BRIDGE_SITE),
    ],
)
def test_publish_encodes_only_final_envelope(runtime, publisher_type, state, site):
    runtime._state = state
    publisher = publisher_type(runtime, ("127.0.0.1", 1), KEY)
    with patch.object(labview_telemetry.json, "dumps", wraps=json.dumps) as encode:
        assert publisher.publish_once()
        assert not publisher.publish_once()
        encode.assert_called_once()
    packet = publisher.outbox.peek()["packet"]
    assert packet["source_site"] == site
    assert packet == encode.call_args.args[0]
    assert all(record["data"] is None for record in packet["data"]["banks"])
    if site == dual.BRIDGE_SITE:
        assert all(
            r["error"]["source"] == "LABVIEW_WAITING_FOR_NEW_SNAPSHOT"
            for r in packet["data"]["banks"]
        )
    else:
        native.validate_standard_packet(packet)


def test_vi_ingress_encodes_decoded_records_without_native_placeholders(runtime):
    publisher = dual.DualModeTelemetryPublisher(runtime, ("127.0.0.1", 1), KEY)
    raw = xml()
    assert publisher.ingest(raw, "127.0.0.1")["sequence"] == 1
    head = publisher.outbox.peek()
    publisher.outbox.acknowledge(head["relay_id"], head["message_id"])
    with (
        patch.object(native, "_record", side_effect=AssertionError("unused native bank")),
        patch.object(labview_telemetry.json, "dumps", wraps=json.dumps) as encode,
    ):
        assert publisher.ingest(raw, "127.0.0.1")["sequence"] == 2
        assert not publisher.publish_once()
        encode.assert_called_once()
    packet = publisher.outbox.peek()["packet"]
    assert packet["data"]["banks"] == dual.decode_snapshot_xml(raw)
    assert packet["source_site"] == dual.BRIDGE_SITE
    assert packet["producer_kind"] == "copied_acquisition"


def test_invalid_final_packet_does_not_advance_sequence_or_freshness(runtime):
    publisher = dual.DualModeTelemetryPublisher(runtime, ("127.0.0.1", 1), KEY)
    records = dual.decode_snapshot_xml(xml())
    records.reverse()
    with (
        patch.object(dual, "decode_snapshot_xml", return_value=records),
        pytest.raises(ValueError, match="order/schema"),
    ):
        publisher.ingest(xml(), "127.0.0.1")
    assert publisher.sequence == publisher.vi_accepted == 0
    assert publisher.last_vi_receipt is publisher.identity is None
    assert publisher.outbox.peek() is None
    with pytest.raises(RuntimeError, match="still arriving"):
        publisher.assert_initialize_allowed()
    with pytest.raises(CommandError, match="sequence"):
        native.standard_packet(runtime.snapshot(), -1)


def test_vi_rejects_bad_pinned_descriptor_before_first_publication(runtime):
    publisher = dual.DualModeTelemetryPublisher(runtime, ("127.0.0.1", 1), KEY)
    native.schemas()[native.BANKS[0]]["type"] = "invalid"
    with pytest.raises(ValueError, match="datatype"):
        publisher.ingest(xml(), "127.0.0.1")
    assert publisher.vi_accepted == 0
    assert publisher.outbox.peek() is None


@pytest.mark.parametrize("state,previous", [("FAULT", "LABVIEW_BRIDGE"), ("IDLE", "PYTHON_NATIVE")])
def test_bad_publication_does_not_change_last_accepted_mode_or_vi_age(runtime, state, previous):
    runtime._state = state
    publisher = dual.DualModeTelemetryPublisher(runtime, ("127.0.0.1", 1), KEY, clock=lambda: 10.0)
    publisher.last_vi_receipt = 8.0
    publisher.mode = previous
    native.schemas()[native.BANKS[0]]["type"] = "invalid"
    with pytest.raises(ValueError, match="datatype"):
        publisher.publish_once()
    assert publisher.mode == previous and publisher.last_vi_receipt == 8.0
    assert publisher.sequence == 0 and publisher.identity is None
    assert publisher.outbox.peek() is None
