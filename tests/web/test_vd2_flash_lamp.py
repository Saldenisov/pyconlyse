from contextlib import contextmanager
from importlib import import_module
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from DeviceServers.control.vd2_lamp_gate.usb_gate import LampGateTransportError
from web.backend import vd2_flash_lamp
from web.backend.vd2_flash_lamp import FlashLamp, LampGateError
from web.backend.vd2_measurement_protocol import PhaseRequest


def test_manual_status_for_older_firmware_reads_once_and_keeps_relay_unchanged(monkeypatch):
    lamp = FlashLamp("", ethernet_host="10.20.30.48")
    monkeypatch.setattr(lamp._arduino_monitor, "status", lambda **_: (None, None))
    requests = []

    def read():
        requests.append("STATUS")
        return SimpleNamespace(glow_present=False, relay_requested=False)

    monkeypatch.setattr(lamp._gate, "read_status", read)
    assert lamp.arduino_status()["input_d2"] is None
    for _ in range(2):
        state = lamp.arduino_status(refresh=True)
        assert state["connected"] and state["mode"] == "manual"
        assert state["input_d2"] is False and state["relay_requested"] is False
    assert requests == ["STATUS"]


class FakeGate:
    def __init__(self):
        self.active = False
        self.events = []

    def enable(self):
        self.events.append("ARM")
        self.active = True

    def check(self, **_):
        return SimpleNamespace(relay_requested=self.active, glow_present=True)

    @contextmanager
    def session(self):
        self.events.append("BLOCK")
        self.active = False
        try:
            yield self
        finally:
            self.events.append("BLOCK")
            self.active = False


def test_capture_revokes_manual_permission_and_does_not_restore_it():
    lamp = FlashLamp("fake")
    lamp._gate = gate = FakeGate()
    lamp.set_manual(True)
    assert lamp.status()["relay_requested"] is True
    with lamp.recording() as session:
        assert not session.check().relay_requested
        assert lamp.status()["managed"] is True
        with pytest.raises(LampGateError, match="measurement controls"):
            lamp.set_manual(True)
    assert lamp.status()["relay_requested"] is False
    assert gate.events == ["BLOCK", "ARM", "BLOCK", "BLOCK", "BLOCK"]


def test_warm_capture_renews_idle_timeout_and_blocks_when_it_expires(monkeypatch):
    class IdleTimer:
        def __init__(self, delay, callback, args):
            assert delay == 60
            self.fire = lambda: callback(*args)
            self.cancelled = False

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(vd2_flash_lamp, "Timer", IdleTimer)
    monkeypatch.setattr(vd2_flash_lamp, "monotonic", lambda: 60)
    lamp = FlashLamp("fake")
    lamp._gate = gate = FakeGate()
    with lamp.recording(keep_warm=lambda: True) as session:
        session.enable()
    first_timer = lamp._idle_timer
    assert lamp.warm_available() and gate.active

    with lamp.recording(keep_warm=lambda: True) as session:
        assert first_timer.cancelled
        assert session.check().relay_requested
        first_timer.fire()
        assert gate.active

    lamp._idle_timer.fire()
    assert not gate.active
    assert gate.events == ["BLOCK", "ARM", "BLOCK"]


@pytest.mark.parametrize("enabled", [False, True])
def test_manual_request_recovers_lost_permission_through_a_fresh_verified_block(enabled):
    class DroppedGate(FakeGate):
        lost = False

        def check(self, **kwargs):
            if self.lost:
                raise LampGateError("VD2 lamp gate did not confirm relay permission")
            return super().check(**kwargs)

        @contextmanager
        def session(self):
            self.events.append("BLOCK")
            self.active = False
            self.lost = False
            try:
                yield self
            finally:
                if self.lost:
                    self.events.append("BLOCK failed")
                    raise LampGateTransportError("Old connection is closed")
                self.events.append("BLOCK")
                self.active = False

    lamp = FlashLamp("fake")
    lamp._gate = gate = DroppedGate()
    lamp.set_manual(True)
    gate.active = False
    gate.lost = True
    assert lamp.status()["relay_requested"] is None
    assert gate.events == ["BLOCK", "ARM"]
    lamp.set_manual(enabled)
    assert lamp.status()["relay_requested"] is enabled
    assert gate.events == ["BLOCK", "ARM", "BLOCK failed", "BLOCK", "ARM" if enabled else "BLOCK"]


@pytest.mark.parametrize("ready_at", [3, None])
def test_preparation_waits_for_boot_and_never_arms(monkeypatch, ready_at):
    now = 0
    attempts = []
    lamp = FlashLamp("", ethernet_host="10.20.30.48")

    def wait(interval):
        nonlocal now
        now += interval

    def block(enabled, *, retry_connect):
        assert enabled is False
        assert retry_connect is False
        attempts.append(now)
        if ready_at is None or now < ready_at:
            raise LampGateTransportError("Ethernet connection failed")

    monkeypatch.setattr(vd2_flash_lamp, "monotonic", lambda: now)
    monkeypatch.setattr(vd2_flash_lamp, "sleep", wait)
    monkeypatch.setattr(lamp, "set_manual", block)
    if ready_at is None:
        with pytest.raises(LampGateError, match="No verified BLOCK within 20 s: Ethernet connection failed"):
            lamp.verify_for_preparation()
        assert attempts == list(range(21))
    else:
        lamp.verify_for_preparation()
        assert attempts == [0, 1, 2, 3]


def test_ethernet_retries_only_the_pre_arm_verified_block(monkeypatch):
    class DroppedGate(FakeGate):
        attempts = 0

        @contextmanager
        def session(self):
            self.attempts += 1
            if self.attempts < 3:
                raise LampGateTransportError("Arduino refused the new connection")
            with super().session() as gate:
                yield gate

        def enable(self):
            self.events.append("ARM")
            raise LampGateTransportError("ARM acknowledgement was lost")

    lamp = FlashLamp("", ethernet_host="10.20.30.48")
    lamp._gate = gate = DroppedGate()
    waits = []
    monkeypatch.setattr(vd2_flash_lamp, "sleep", waits.append)

    with pytest.raises(LampGateTransportError, match="ARM acknowledgement"):
        lamp.set_manual(True)

    assert gate.attempts == 3
    assert waits == [1, 1]
    assert gate.events == ["BLOCK", "ARM", "BLOCK"]
    assert lamp.status()["relay_requested"] is None


@pytest.mark.parametrize("phase,dark,time_range,flash,armed", [
    ("BRUIT", False, "1 us", True, False), ("BASE", False, "1 us", True, True),
    ("ABSORPTION", False, "5 µs", True, True), ("BASE", True, "1 us", True, False),
    ("BASE", False, "10 us", False, False), ("BRUIT", False, "1 ms", False, False),
])
def test_direct_recording_routes_flash_by_phase(tmp_path, monkeypatch, phase, dark, time_range, flash, armed):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web" / "backend"))
    direct = import_module("vd2_direct_recording")
    lamp = FlashLamp("fake")
    lamp._gate = gate = FakeGate()
    configuration = json.dumps({"rate_hz": 5, "dark_checkout": dark, "time_range": time_range})
    blocked = ["BLOCK"] if flash else []

    def start(start_phase):
        assert start_phase == phase and gate.events == blocked
        gate.events.append("StartPhase")
        return configuration

    def buffer(count):
        assert count == 1 and gate.active is armed
        gate.events.append("BufferSequence")

    def stop():
        assert not gate.active
        gate.events.append("StopLive")

    coordinator = SimpleNamespace(GetState=lambda: configuration, StartPhase=start,
                                  PhaseConfiguration=lambda: configuration, StopLive=stop)
    ccd = SimpleNamespace(BufferSequence=buffer)
    target = tmp_path / f"{phase}.his"
    request = PhaseRequest(phase, 1, str(tmp_path), "sample", str(target))

    monkeypatch.setattr(direct, "recording_axes", lambda _: [None, ((), "mock", None)])
    monkeypatch.setattr(direct, "_machine", lambda *_: {})
    monkeypatch.setattr(direct, "_wait_ready", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(direct, "_sequence_frames", lambda *_: iter([1]))
    monkeypatch.setattr(direct, "_write_sequence", lambda path, count, axes, frames, rate: path.write_bytes(bytes(frames)))
    direct.record_direct_phase(request, coordinator, ccd, lambda **_: None, lambda *_args, **_kwargs: None,
                               lambda _: None, flash_lamp=lamp)
    assert target.read_bytes() == b"\x01"
    assert gate.events == [*blocked, "StartPhase", *(["ARM"] if armed else []), "BufferSequence", *blocked, "StopLive"]


def test_10_hz_bruit_stops_live_and_fires_external_clock_with_lamp_blocked(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web" / "backend"))
    direct = import_module("vd2_direct_recording")
    lamp = FlashLamp("fake")
    lamp._gate = gate = FakeGate()
    configuration = json.dumps({"rate_hz": 10, "dark_checkout": False, "time_range": "1 us"})
    state = {"state": "RUNNING", "phase": "live", "prepared": True, "time_range": "1 us",
             "values": {"streak_mode": "Operate"}}

    def stop_live():
        assert not gate.active
        gate.events.append("StopLive")
        state.update(state="ON", phase="idle")

    def arm(source):
        assert state["state"] == "ON" and state["phase"] == "idle"
        assert source == 1 and not gate.active
        gate.events.append("ArmPaired")
        return configuration

    def fire():
        assert not gate.active
        gate.events.append("FirePaired")

    def write(path, count, axes, frames, rate):
        assert (count, rate) == (2, 10)
        path.write_bytes(bytes(frames))

    coordinator = SimpleNamespace(
        GetState=lambda: json.dumps(state), StopLive=stop_live, ArmPaired=arm, FirePaired=fire,
        PairedConfiguration=lambda: configuration, StopPaired=lambda: gate.events.append("StopPaired"),
    )
    target = tmp_path / "BRUIT.his"
    request = PhaseRequest("BRUIT", 2, str(tmp_path), "sample", str(target), paired_dark_trigger=1)
    monkeypatch.setattr(direct, "recording_axes", lambda _: [None, ((), "mock", None)])
    monkeypatch.setattr(direct, "_machine", lambda *_: {})
    monkeypatch.setattr(direct, "_sequence_frames", lambda *_: iter([1, 2]))
    monkeypatch.setattr(direct, "_write_sequence", write)
    updates = []
    result, _ = direct.record_direct_phase(
        request, coordinator, object(), lambda **status: updates.append(status),
        lambda *_args, **_kwargs: None, lambda _: None, flash_lamp=lamp,
    )
    assert result.direct_rate_hz == 10 and target.read_bytes() == b"\x01\x02"
    assert gate.events == ["BLOCK", "StopLive", "ArmPaired", "FirePaired", "BLOCK", "StopPaired"]
    assert [status["frames_recorded"] for status in updates if "frames_recorded" in status] == [0, 1, 2]
