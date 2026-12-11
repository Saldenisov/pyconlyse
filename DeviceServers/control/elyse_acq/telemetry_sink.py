"""Authenticated, RAM-only Everest telemetry sink; no control or archive adapter.

Keep one latest value per publication and one receipt digest per relay. ACK means
accepted into this process's RAM, not durable storage. A receiver restart loses
values and deduplication state; the first signed message establishes a new FIFO
baseline, which may be greater than one when XP has already delivered messages.
"""
from __future__ import annotations

import copy
import datetime
import hashlib
import hmac
import math
import socketserver
import threading
import time
import uuid

from legacy.xp_acq_agent.elyse_agent.protocol import recv_message, send_message
from legacy.xp_acq_agent.elyse_agent.supervision_wire import validate_key
from legacy.xp_acq_agent.elyse_agent.telemetry_relay import DeadlineSocket, MAX_RELAY_FRAME, canonical, sign
from legacy.xp_acq_agent.elyse_agent.labview_telemetry import ALL_PUBLICATIONS, validate_packet
from legacy.xp_acq_agent.elyse_agent.shared_state import (
    BANKS, SNAPSHOT_PUBLICATION, expand_snapshot, validate_snapshot_packet,
)
from legacy.xp_acq_agent.elyse_agent.cooling_safety import CoolingSafety, decode_publications
from legacy.xp_acq_control.elyse_agent.shared_state import (
    expand_snapshot as expand_python_snapshot,
)
from legacy.xp_acq_control.elyse_agent.native_telemetry import validate_standard_packet as validate_python_snapshot


class TelemetrySinkStore:
    def __init__(self, key, clock=time.monotonic, max_relays=64, permitted_producer_kind=None,
                 cooling=None):
        if type(max_relays) is not int or not 1 <= max_relays <= 1024:
            raise ValueError("relay session limit must be an integer from 1 to 1024")
        self.key = validate_key(key)
        if permitted_producer_kind not in (None, 'fixture', 'copied_acquisition', 'python_acquisition', 'unified_acquisition'):
            raise ValueError('invalid producer-kind filter')
        self.permitted_producer_kind = permitted_producer_kind
        self.clock = clock
        self.lock = threading.RLock()
        self.max_relays = max_relays
        self.receiver_session = uuid.uuid4().hex
        self.relays = {}
        self.latest = {}
        self.shared_snapshot_seen = False
        self.received = self.duplicates = 0
        self.closed = False
        self.producer_session = None
        self.producer_sequence = -1
        self.retired_producer_sessions = set()
        self.max_producer_sessions = max_relays
        self.rejections = {}
        self.last_receipt = None
        self.unified_relay = None
        self.active_kind = None
        self.cooling = cooling if cooling is not None else CoolingSafety(clock=clock)

    def _reject(self, reason, message):
        self.rejections[reason] = self.rejections.get(reason, 0) + 1
        raise ValueError(message)

    def accept(self, request):
        if type(request) is not dict or set(request) != {"body", "nonce", "signature"}:
            raise ValueError("invalid signed telemetry request")
        nonce = request["nonce"]
        if not isinstance(nonce, str) or len(nonce) != 32 or any(c not in "0123456789abcdef" for c in nonce):
            raise ValueError("invalid telemetry nonce")
        signed = dict(body=request["body"], nonce=nonce)
        signature = request["signature"]
        expected = sign(self.key, "ACQ-TELEMETRY-REQUEST-1", signed)
        if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
            raise ValueError("telemetry authentication failed")
        body = request["body"]
        if type(body) is not dict or set(body) != {
                "schema_version", "relay_id", "message_id", "received_utc_on_xp",
                "age_seconds_on_xp", "packet", "hardware_writes"}:
            raise ValueError("invalid telemetry body schema")
        relay_id, message_id = body["relay_id"], body["message_id"]
        if (type(body["schema_version"]) is not int or body["schema_version"] != 1
                or body["hardware_writes"] is not False
                or not isinstance(relay_id, str) or len(relay_id) != 32
                or any(c not in "0123456789abcdef" for c in relay_id)
                or type(message_id) is not int or not 1 <= message_id <= 9007199254740991
                or not isinstance(body["received_utc_on_xp"], str)
                or type(body["age_seconds_on_xp"]) not in (int, float)
                or not math.isfinite(body["age_seconds_on_xp"]) or body["age_seconds_on_xp"] < 0):
            raise ValueError("invalid telemetry body values")
        packet = body["packet"]
        is_snapshot = isinstance(packet, dict) and packet.get('publication') == SNAPSHOT_PUBLICATION
        is_python = isinstance(packet, dict) and packet.get('producer_kind') == 'python_acquisition'
        unified = self.permitted_producer_kind == 'unified_acquisition'
        if unified:
            expected_site = ('xp_unified_python_owner_27_banks' if is_python
                             else 'xp_unified_labview_bridge_27_banks')
            if (not is_snapshot or packet.get('producer_kind') not in ('python_acquisition', 'copied_acquisition')
                    or packet.get('source_site') != expected_site):
                raise ValueError('Unified receiver requires the single XP mode-arbitrated publisher')
        if is_python:
            if self.permitted_producer_kind not in ('python_acquisition', 'unified_acquisition') or not is_snapshot:
                raise ValueError('Python publisher requires explicit exclusive source selection')
            validate_python_snapshot(packet)
        elif is_snapshot:
            validate_snapshot_packet(packet)
        else:
            validate_packet(packet, ALL_PUBLICATIONS)
        if not unified and self.permitted_producer_kind is not None and packet['producer_kind'] != self.permitted_producer_kind:
            raise ValueError('producer kind is not permitted by this receiver')
        identity = dict(body)
        identity.pop("age_seconds_on_xp")  # Age increases on a legitimate retransmission.
        digest = hashlib.sha256(canonical(identity)).hexdigest()
        with self.lock:
            if self.closed:
                raise RuntimeError("telemetry store is closed")
            producer_session = packet["session_id"]
            boot_changed = producer_session != self.producer_session
            if producer_session in self.retired_producer_sessions:
                self._reject("retired_producer_session", "Retired producer session cannot overwrite current telemetry")
            if unified and not boot_changed and self.unified_relay != relay_id:
                self._reject("competing_relay", "Unified boot cannot introduce a competing relay")
            previous = self.relays.get(relay_id)
            duplicate = previous is not None and message_id == previous["message_id"]
            if duplicate:
                if previous["digest"] != digest:
                    self._reject("relay_id_reused", "telemetry ID reused with different content")
                self.duplicates += 1
            else:
                if previous is not None and message_id != previous["message_id"] + 1:
                    self._reject("relay_out_of_order", "telemetry FIFO message out of order")
                if previous is None and len(self.relays) >= self.max_relays:
                    # Do not evict an identity and silently accept its old replay.
                    self._reject("relay_session_limit", "telemetry relay session capacity reached")
                duplicate = self._publish(body, is_snapshot, is_python, unified, boot_changed)
                self.relays[relay_id] = dict(message_id=message_id, digest=digest)
                if not duplicate:
                    # Ingress drives alarm observations even without an HTTP reader.
                    self.snapshot()
        ack_body = dict(accepted=True, duplicate=duplicate, relay_id=relay_id, message_id=message_id,
                        storage_mode="ram_latest", durable=False)
        signed_ack = dict(body=ack_body, nonce=nonce)
        return dict(signed_ack, signature=sign(self.key, "ACQ-TELEMETRY-ACK-1", signed_ack))

    def _publish(self, body, is_snapshot, is_python, unified, boot_changed):
        packet = body["packet"]
        if boot_changed and self.producer_session is not None:
            if len(self.retired_producer_sessions) + 1 >= self.max_producer_sessions:
                self._reject("producer_session_limit", "telemetry producer session capacity reached")
        if not boot_changed:
            if self.shared_snapshot_seen and not is_snapshot:
                self._reject("mixed_snapshot_schema", "cannot mix partial publications into a coherent snapshot")
            if not unified and packet["producer_kind"] != self.active_kind:
                self._reject("mixed_producer_kind", "producer kind changed within the same boot")
            if is_snapshot and packet["sequence"] <= self.producer_sequence:
                self._reject("replayed_sequence", "telemetry snapshot sequence regressed or repeated")
            previous = self.latest.get(packet["publication"]) if not is_snapshot else None
            if previous and packet["sequence"] <= previous["body"]["packet"]["sequence"]:
                if packet == previous["body"]["packet"]:
                    # A copied publication retried with a different relay envelope.
                    self.duplicates += 1
                    return True
                self._reject("replayed_sequence", "telemetry publication sequence regressed or repeated")

        expanded = ((expand_python_snapshot(packet) if is_python else expand_snapshot(packet))
                    if is_snapshot else {packet["publication"]: packet})
        received_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        received_at = self.clock()
        if boot_changed:
            if self.producer_session is not None:
                self.retired_producer_sessions.add(self.producer_session)
            self.latest.clear()
            self.producer_session = packet["session_id"]
        self.producer_sequence = packet["sequence"]
        self.shared_snapshot_seen = is_snapshot
        self.active_kind = packet["producer_kind"]
        if unified:
            self.unified_relay = body["relay_id"]
        for name, item in expanded.items():
            bank_body = dict(body, packet=copy.deepcopy(item))
            self.latest[name] = dict(body=bank_body, received_at=received_at, received_utc=received_utc)
        self.received += 1
        self.last_receipt = dict(
            producer_session=self.producer_session, producer_sequence=self.producer_sequence,
            producer_kind=self.active_kind, source_site=packet.get("source_site"),
            source_seconds_1904=packet["source_seconds_1904"], receiver_session=self.receiver_session,
            relay_id=body["relay_id"], message_id=body["message_id"],
            received_utc_on_xp=body["received_utc_on_xp"], received_utc_on_everest=received_utc,
            age_seconds_on_xp=body["age_seconds_on_xp"], received_at=received_at,
        )
        return False

    def snapshot(self):
        with self.lock:
            now = self.clock()
            publications = {}
            for name, entry in self.latest.items():
                packet = copy.deepcopy(entry["body"]["packet"])
                age = entry["body"]["age_seconds_on_xp"] + max(0, now - entry["received_at"])
                packet.update(age_seconds=age, stale=age >= 2,
                              received_utc_on_everest=entry["received_utc"],
                              relay_id=entry["body"]["relay_id"], message_id=entry["body"]["message_id"])
                publications[name] = packet
            circuits, active = decode_publications(publications)
            identity = tuple((name, publications.get(name, {}).get("relay_id"),
                              publications.get(name, {}).get("message_id"))
                             for name in ("C3_IN_DIO96", "C4_IN_DIO96", "EPS"))
            self.cooling.observe(circuits, active, observation_id=identity)
            self.cooling.tick(automatic_stop_available=False)
            source = "python_daqmx_acquisition" if (self.active_kind == 'python_acquisition'
                or self.permitted_producer_kind == 'python_acquisition') else "copied_labview_telemetry"
            receipt = dict(self.last_receipt) if self.last_receipt is not None else None
            if receipt is not None:
                receipt["everest_residence_seconds"] = max(0, now - receipt.pop("received_at"))
            return dict(source=source, hardware_writes=False,
                        hardware_writes_interpretation="Telemetry publication only, not authority of the XP card owner",
                        active_producer_kind=self.active_kind,
                        producer_session=self.producer_session, last_receipt=receipt,
                        storage_mode="ram_latest", durable=False, history_available=False,
                        reset_on_restart=True, receiver_session=self.receiver_session,
                        relay_sessions=len(self.relays), max_relay_sessions=self.max_relays,
                        producer_sessions=len(self.retired_producer_sessions) + int(self.producer_session is not None),
                        max_producer_sessions=self.max_producer_sessions, rejections=dict(self.rejections),
                        physical_measurements_verified=False, atomic_across_publications=False,
                        permitted_producer_kind=self.permitted_producer_kind,
                        received_this_process=self.received, duplicate_receipts=self.duplicates,
                        publications=publications,
                        cooling_safety=self.cooling.snapshot(),
                        shared_snapshot_seen=self.shared_snapshot_seen,
                        missing_publications=sorted(set(BANKS if self.shared_snapshot_seen else ALL_PUBLICATIONS) - set(publications)))

    def close(self):
        with self.lock:
            if not self.closed:
                self.latest.clear()
                self.relays.clear()
                self.retired_producer_sessions.clear()
                self.last_receipt = None
                self.closed = True
                if self.cooling.journal is not None:
                    self.cooling.journal.close()


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        if self.client_address[0] not in self.server.permitted_peers:
            return
        try:
            bounded = DeadlineSocket(self.request, time.monotonic() + 2)
            request = recv_message(bounded, MAX_RELAY_FRAME)
            reply = self.server.store.accept(request)
            send_message(bounded, reply, MAX_RELAY_FRAME)
        except Exception:
            # No trusted positive ACK: XP keeps the head for a later retry.
            return


class TelemetrySinkServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    # server_close joins bounded in-flight handlers before the store is closed.
    daemon_threads = False
    allow_reuse_address = True

    def __init__(self, address, store, permitted_peers=("10.20.30.10",)):
        self.store, self.permitted_peers = store, tuple(permitted_peers)
        super().__init__(address, _Handler)
