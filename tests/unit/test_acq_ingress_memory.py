"""Synthetic XP relay and ingress only. No listener, network or NI runtime."""

import io
import socketserver
import struct
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from DeviceServers.control.elyse_acq.telemetry_sink import TelemetrySinkServer
from legacy.xp_acq_agent.elyse_agent import (
    protocol,
    shared_state,
    shared_state_receiver,
    telemetry_relay,
)
from legacy.xp_acq_control.elyse_agent import protocol as control_protocol
from legacy.xp_acq_control.elyse_agent import shared_state as control_state
from legacy.xp_acq_control.elyse_agent import shared_state_receiver as control_receiver
from legacy.xp_acq_control.elyse_agent import telemetry_relay as control_relay
from legacy.xp_acq_control.elyse_agent.dual_mode_telemetry import (
    DualModeTelemetryPublisher,
)

from tests.unit.test_acq_shared_state_transport import KEY, xml_fixture


@pytest.mark.parametrize("wire", [protocol, control_protocol])
def test_fragmented_frame_does_not_hold_every_recv_result(wire):
    class Fragment(bytes):
        live = 0

        def __new__(cls):
            cls.live += 1
            return super().__new__(cls, b"x")

        def __del__(self):
            type(self).live -= 1

    def recv(size):
        assert Fragment.live < 4
        return Fragment()

    assert wire.recv_exact(SimpleNamespace(recv=recv), 65537) == b"x" * 65537
    with pytest.raises(EOFError, match="connection closed"):
        wire.recv_exact(SimpleNamespace(recv=Mock(side_effect=[b"x", b""])), 2)


@pytest.mark.parametrize(
    "receiver, state, wire",
    [
        (shared_state_receiver, shared_state, protocol),
        (control_receiver, control_state, control_protocol),
    ],
)
def test_xml_ingress_across_read_boundaries_acks_only_complete_frames(
    receiver, state, wire
):
    store = state.SharedStateStore("fixture")
    xml = b" " * 65536 + xml_fixture(8)
    for payload in (xml[:-1], xml):
        source = io.BytesIO(struct.pack("!I", len(xml)) + payload)
        output = io.BytesIO()
        connection = SimpleNamespace(
            recv=source.read, sendall=output.write, settimeout=lambda timeout: None
        )
        receiver._Handler(connection, ("127.0.0.1", 1), SimpleNamespace(store=store))
        output.seek(0)
        reply = wire.recv_message(
            SimpleNamespace(recv=output.read), state.MAX_XML_BYTES
        )
        assert reply["ok"] is (payload == xml)
    assert store.snapshot()["accepted"] == store.snapshot()["rejected"] == 1
    assert store.outbox.peek()["packet"]["data"]["banks"][0]["data"] == 8


@pytest.mark.parametrize("module", [shared_state, control_state])
def test_status_preserves_count_without_copying_the_decoded_snapshot(module):
    store = module.SharedStateStore("fixture")
    assert store.snapshot()["bank_count"] == 0
    with patch.object(module, "copy") as copier:
        store.ingest(xml_fixture(5), "127.0.0.1")
        copier.deepcopy.assert_not_called()
    head = store.outbox.peek()
    assert head["packet"]["data"]["banks"][0]["data"] == 5
    store.outbox.acknowledge(head["relay_id"], head["message_id"])
    assert store.snapshot()["bank_count"] == 27
    assert store.outbox.status()["pending"] == 0


@pytest.mark.parametrize("module", [telemetry_relay, control_relay])
def test_worker_decodes_only_once_per_attempt_and_retains_failed_head(module):
    box = module.TelemetryOutbox()
    box.enqueue("{}", "fixture UTC")
    relay = module.TelemetryRelay(box, ("127.0.0.1", 1), KEY)

    def fail(*args, **kwargs):
        relay._stop.set()
        raise OSError("offline")

    with (
        patch.object(module.socket, "create_connection", fail),
        patch.object(box, "peek", wraps=box.peek) as peek,
    ):
        relay._run()
        peek.assert_called_once_with()
    assert box.status()["pending"] == 1
    assert relay.status()["last_error"] == "offline"


@pytest.mark.parametrize(
    "factory",
    [
        shared_state_receiver.SharedStateServer,
        control_receiver.SharedStateServer,
        TelemetrySinkServer,
    ],
)
def test_worker_slots_reject_excess_and_recover_after_failures(factory):
    address = ("127.0.0.1", 0)
    store = shared_state.SharedStateStore("fixture")
    with patch.object(socketserver.TCPServer, "__init__", return_value=None):
        server = factory(address, store)
    server.shutdown_request = Mock()
    with patch.object(socketserver.ThreadingMixIn, "process_request") as start:
        for index in range(server.max_handlers):
            server.process_request(index, address)
        server.process_request("excess", address)
        assert start.call_count == server.max_handlers == 4
        server.shutdown_request.assert_called_once_with("excess")
        if factory is not TelemetrySinkServer:
            assert store.snapshot()["rejected"] == 1
            assert store.snapshot()["bank_count"] == 0
        with patch.object(
            socketserver.ThreadingMixIn, "process_request_thread", side_effect=OSError
        ):
            with pytest.raises(OSError):
                server.process_request_thread(0, address)
        start.side_effect = RuntimeError("thread unavailable")
        with pytest.raises(RuntimeError, match="thread unavailable"):
            server.process_request("cannot-start", address)
        start.side_effect = None
        server.process_request("next", address)
        start.assert_called_with(server, "next", address)


@pytest.mark.parametrize(
    "factory",
    [shared_state_receiver.SharedStateServer, control_receiver.SharedStateServer],
)
def test_overload_blocks_initialize_before_shutdown_without_refreshing_data(factory):
    runtime = SimpleNamespace(_lock=threading.RLock())
    publisher = DualModeTelemetryPublisher(
        runtime, ("127.0.0.1", 1), KEY, clock=lambda: 10.0
    )
    publisher.last_vi_receipt = 5.0
    address = ("127.0.0.1", 0)
    with patch.object(socketserver.TCPServer, "__init__", return_value=None):
        server = factory(address, publisher)

    def shutdown(request):
        with (
            runtime._lock,
            pytest.raises(RuntimeError, match="LabVIEW telemetry is still arriving"),
        ):
            publisher.assert_initialize_allowed()

    server.shutdown_request = Mock(side_effect=shutdown)
    with patch.object(socketserver.ThreadingMixIn, "process_request"):
        for index in range(server.max_handlers):
            server.process_request(index, address)
        server.process_request("excess", address)
    server.shutdown_request.assert_called_once_with("excess")
    status = publisher.status()
    assert status["vi_age_seconds"] == 5.0
    assert status["vi_rejected"] == 1 and status["vi_accepted"] == 0
    assert status["pending"] == 0 and status["publication_sequence"] == 0


@pytest.mark.parametrize(
    "factory",
    [shared_state_receiver.SharedStateServer, control_receiver.SharedStateServer],
)
def test_start_failure_marks_busy_before_returning_to_socketserver(factory):
    address = ("127.0.0.1", 0)
    store = shared_state.SharedStateStore("fixture")
    with patch.object(socketserver.TCPServer, "__init__", return_value=None):
        server = factory(address, store)
    with (
        patch.object(
            socketserver.ThreadingMixIn,
            "process_request",
            side_effect=RuntimeError("busy"),
        ),
        pytest.raises(RuntimeError, match="busy"),
    ):
        server.process_request("failed", address)
    assert store.snapshot()["rejected"] == 1
    assert store.snapshot()["last_error"] == "VI_INGRESS_BUSY"
