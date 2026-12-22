from contextlib import contextmanager
from importlib import import_module
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from DeviceServers.control.vd2_lamp_gate.usb_gate import LampGateTransportError
from DeviceServers.control.vd2_lamp_gate import usb_gate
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
        assert state["input_d2"] is None and state["simmer_confirmed"] is False
        assert state["relay_requested"] is False
    assert requests == ["STATUS"]


@pytest.mark.parametrize(("frame", "source", "message"), [
    (b"0 0 A0 531 517 544 0", "A0_MONITOR", "A0 monitor only"),
    (b"0 0 A0 0 0 531 1", "A0", "A0 simmer signal not accepted"),
    (b"0 0", "D2", "D2 readback is LOW"),
])
def test_flash_fault_uses_monitor_identity_not_control_bit(monkeypatch, frame, source, message):
    lamp = FlashLamp("", ethernet_host="unused")
    monitor = lamp._arduino_monitor
    assert monitor.simmer_source() is None

    class Channel:
        def read_until(self, size, allow_timeout):
            monitor._stop.set()
            return b"VD2-LAMP/1 EVENT " + frame + b"\r\n"

    monitor._listen(Channel())
    assert lamp.status()["simmer_source"] == source

    class FakeConnection:
        requires_permit_renewal = False

        def write(self, payload):
            self.command = payload.strip()

        def read_until(self, size):
            return self.command + b" 0 0\r\n"

        def close(self):
            pass

    @contextmanager
    def open_connection():
        yield FakeConnection()

    monkeypatch.setattr(lamp._gate, "_open", open_connection)
    with pytest.raises(LampGateError, match=message):
        lamp.set_manual(True)
    fault = lamp._gate.faults[-1]["message"]
    assert message in fault
    if source.startswith("A0"):
        assert "D2" not in fault.split()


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


@pytest.mark.parametrize("outcome", [
    "stable", "already_lit", "permit", "unsupported", "timeout", "lost", "disconnect", "no_block", "lost_on_close",
])
def test_simmer_only_never_arms_or_resends_ignite(monkeypatch, outcome):
    lamp = FlashLamp("", ethernet_host="unused")
    monitor = lamp._arduino_monitor
    monkeypatch.setattr(monitor, "status", lambda **_: (usb_gate.LampGateState(False, False), "now"))
    monkeypatch.setattr(monitor, "simmer_source", lambda: "A0")
    monkeypatch.setattr(monitor, "edges", lambda: {"a0_adc": 12})
    now = [0.0]
    monkeypatch.setattr(usb_gate, "monotonic", lambda: now[0])
    monkeypatch.setattr(usb_gate, "sleep", lambda delay: now.__setitem__(0, now[0] + delay))
    monkeypatch.setattr(usb_gate, "IGNITION_WAIT_SECONDS", 0.3)
    calls = []

    class Connection:
        requires_permit_renewal = False
        supports_ignition = outcome != "unsupported"

        def write(self, payload):
            calls.append(payload.strip().split()[1].decode())

        def read_until(self, size):
            command = calls[-1]
            if outcome == "disconnect" and command == "IGNITE":
                raise LampGateTransportError("No reply")
            lit = outcome == "already_lit" or (
                calls.count("IGNITION") >= 2 and outcome != "timeout"
                and (outcome != "lost" or command == "IGNITION")
                and (outcome != "lost_on_close" or command != "BLOCK")
            )
            permit = outcome == "permit" or (outcome == "no_block" and command == "BLOCK")
            return f"VD2-LAMP/1 {command} {int(lit)} {int(permit)}\r\n".encode()

        def close(self):
            pass

    @contextmanager
    def connect():
        yield Connection()

    monkeypatch.setattr(lamp._gate, "_open", connect)
    if outcome == "stable":
        lamp.ignite_simmer()
        assert calls == ["STATUS", "BLOCK", "IGNITE", "IGNITION", "IGNITION", "STATUS", "BLOCK"]
        assert lamp.status()["relay_requested"] is False
    else:
        with pytest.raises(LampGateError):
            lamp.ignite_simmer()
    assert calls.count("IGNITE") == (0 if outcome in {"already_lit", "permit", "unsupported", "no_block"} else 1)
    assert "ARM" not in calls and "KEEP" not in calls
    assert lamp._gate._connection is None


@pytest.mark.parametrize("condition", ["D2", "A0_MONITOR", "disconnected", "lit", "permit", "clip", "manual", "capture", "missing"])
def test_simmer_rejects_bad_monitor_or_busy_lamp_before_control_socket(monkeypatch, condition):
    lamp = FlashLamp("", ethernet_host="unused")
    lamp._capturing = condition == "capture"
    lamp._manual = object() if condition == "manual" else None
    state = None if condition == "disconnected" else usb_gate.LampGateState(condition == "lit", condition == "permit")
    monitor = lamp._arduino_monitor
    monkeypatch.setattr(monitor, "status", lambda **_: (state, "now"))
    monkeypatch.setattr(monitor, "simmer_source", lambda: condition if condition in {"D2", "A0_MONITOR"} else "A0")
    monkeypatch.setattr(monitor, "edges", lambda: {} if condition == "missing" else {"a0_adc": 1023 if condition == "clip" else 12})
    monkeypatch.setattr(lamp._gate, "_open", lambda: pytest.fail("unexpected control connection"))
    with pytest.raises(LampGateError):
        lamp.ignite_simmer()


@pytest.mark.parametrize(('initial_glow', 'recover', 'operator', 'expected'), [
    (True, True, True, ['ARM']),
    (False, True, True, ['IGNITE', 'IGNITION', 'IGNITION', 'ARM']),
    (False, False, True, ['IGNITE', 'IGNITION', 'IGNITION']),
    (False, True, False, ['ARM']),
])
def test_qualified_simmer_ignition_is_only_requested_by_operator(monkeypatch, initial_glow, recover, operator, expected):
    lamp = FlashLamp('', ethernet_host='unused')
    now = [0.0]
    monkeypatch.setattr(usb_gate, 'monotonic', lambda: now[0])
    monkeypatch.setattr(usb_gate, 'IGNITION_WAIT_SECONDS', 0.2)
    monkeypatch.setattr(usb_gate, 'sleep', lambda delay: now.__setitem__(0, now[0] + delay))
    commands = []

    class Connection:
        requires_permit_renewal = False
        supports_ignition = True

        def write(self, payload):
            self.command = payload.strip().split()[1].decode()
            commands.append(self.command)

        def read_until(self, size):
            glow = initial_glow or (recover and commands.count('IGNITION') >= 2)
            permit = glow and self.command == 'ARM'
            return f'VD2-LAMP/1 {self.command} {int(glow)} {int(permit)}\r\n'.encode()

        def close(self):
            pass

    @contextmanager
    def open_connection():
        yield Connection()

    monkeypatch.setattr(lamp._gate, '_open', open_connection)
    if operator and recover:
        lamp.set_manual(True)
        assert lamp.status()['relay_requested'] is True
        lamp.release_manual()
    elif operator:
        with pytest.raises(LampGateError, match='did not confirm a stable arc'):
            lamp.set_manual(True)
    else:
        with pytest.raises(LampGateError, match='did not confirm simmer'), lamp.recording() as recording:
            recording.enable()
    assert commands[:2] == ['STATUS', 'BLOCK']
    assert [command for command in commands if command not in {'STATUS', 'BLOCK'}] == expected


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


@pytest.mark.parametrize("kind", ["FLUORESCENCE_BRUIT", "FLUORESCENCE"])
def test_fluorescence_records_external_frames_without_warmup_or_flash(tmp_path, monkeypatch, kind):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web" / "backend"))
    direct = import_module("vd2_direct_recording")
    from vd2_measurement_protocol import Vd2MeasurementProtocol
    lamp = FlashLamp("fake")
    lamp._gate = gate = FakeGate()
    request = Vd2MeasurementProtocol._build_request(kind, 2, tmp_path, "sample")
    target = Path(request.his_path)
    target.parent.mkdir()
    state = dict(time_range="1 us", state="RUNNING", phase="live", prepared=True,
                 accelerator_sync=True, trigger_rate_hz=5, camera_backend="dcam")
    config = json.dumps(dict(time_range="1 us", rate_hz=5, phase="BRUIT", ccd_trigger="external",
                             dark_checkout=False, dg_trigger_source=1))
    def start(phase):
        assert phase == "BRUIT" and not gate.active
        gate.events.append("StartPhase")
        return config
    coord = SimpleNamespace(GetState=lambda: json.dumps(state), StartPhase=start,
                            PhaseConfiguration=lambda: config, StopLive=lambda: gate.events.append("StopLive"))
    ccd = SimpleNamespace(BufferSequence=lambda n: gate.events.append(n))
    monkeypatch.setattr(direct, "recording_axes", lambda _: [None, ((), "mock", None)])
    monkeypatch.setattr(direct, "_machine", lambda *_: {})
    monkeypatch.setattr(direct, "_sequence_frames", lambda *_: iter([1, 2]))
    monkeypatch.setattr(direct, "_write_sequence", lambda path, count, axes, frames, rate: path.write_bytes(bytes(frames)))
    def run():
        return direct.record_direct_phase(request, coord, ccd, lambda **_: None,
                                          lambda *a, **k: None, lambda _: None, flash_lamp=lamp)
    state["trigger_rate_hz"] = 10
    with pytest.raises(direct.Vd2ProtocolError, match="5 Hz"):
        run()
    assert not gate.events
    state["trigger_rate_hz"] = 5
    recorded, _ = run()
    assert recorded.phase == ("BRUIT" if kind.endswith("BRUIT") else kind)
    assert target.name == recorded.phase + ".his" and target.read_bytes() == bytes([1, 2])
    assert gate.events == ["BLOCK", "StartPhase", 2, "BLOCK", "StopLive"]


@pytest.mark.parametrize("phase,online", [("BASE", True), ("ABSORPTION", True), ("BASE", False)])
def test_5hz_flash_diode_survives_his_conversion(tmp_path, monkeypatch, phase, online):
    import h5py
    import numpy as np
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web" / "backend"))
    import vd2_direct_recording as direct
    import vd2_phase_waveforms as scope
    from vd2_sequence_processing import process_saved_sequence
    from vd2_waveforms import store_waveforms
    from vd2_measurement_protocol import Vd2MeasurementProtocol
    lamp = FlashLamp("fake")
    lamp._gate = FakeGate()
    config = json.dumps(dict(time_range="1 us", rate_hz=5, phase=phase, dark_checkout=False,
                             camera={"mcp_gain": 10}))
    coord = SimpleNamespace(GetState=lambda: config, StartPhase=lambda _: config,
                            PhaseConfiguration=lambda: config, StopLive=lambda: None)
    axes = ('[Camera],CameraName="test"\r\n', ((450., 500., 550., 600.), "mock", (0, 3)),
            np.asarray([0., .1, .2], dtype="<f4"), {"original_first_us":0, "id":"test", "source_sha256":"test"})
    monkeypatch.setattr(direct, "recording_axes", lambda _: axes)
    monkeypatch.setattr(direct, "_machine", lambda *_: {})
    monkeypatch.setattr(direct, "_wait_ready", lambda *a, **k: None)
    monkeypatch.setattr(direct, "_sequence_frames", lambda *args: (
        (1000000 + i * 200000, 10+i, np.full((3,4), 40000+i, dtype="<u2")) for i in range(3)))

    def open_reader(stack, machine, mode, report, *, flash):
        assert mode == "auto" and flash
        if not online:
            report(photodiode={"frames":0, "status":"unavailable"})
            return None
        class Reader:
            def start(self, recording, mode):
                self.group = recording.file.create_group("oscilloscope")

            def match(self, sequence, ms, warmup):
                if sequence == 11:
                    return
                trace = SimpleNamespace(adc=np.arange(4, dtype=np.int8), dt=1e-9, t0=0.,
                                        gain=.01, offset=0., ceiling=119.)
                t = ms / 1000
                store_waveforms(self.group, sequence, (t, t - .01, t + .01, trace, trace))

            def verify(self):
                report(photodiode={"frames":2, "status":"partial"})
        return Reader()
    monkeypatch.setattr(scope, "capture_scope", open_reader)
    request = Vd2MeasurementProtocol._build_request(phase, 3, tmp_path, "sample", photodiode_mode="auto",
                                                     expected_mcp_gain=10)
    path = Path(request.his_path)
    path.parent.mkdir()
    recorded, _ = direct.record_direct_phase(request, coord, SimpleNamespace(BufferSequence=lambda n: None),
        lambda **kw: None, lambda *a, **k: None, lambda _: None, flash_lamp=lamp)
    result = process_saved_sequence(recorded)
    with h5py.File(result["h5_path"]) as h:
        assert len(h["raw_data"]) == 3
        assert json.loads(h["metadata"].attrs["photodiode"]) == recorded.photodiode
        assert ("oscilloscope" in h) == online
        if online:
            assert h["camera_sequence"][:].tolist() == [10, 11, 12]
            assert h["oscilloscope/camera_sequence"][:].tolist() == [10, 12]
            assert h["oscilloscope/C2/adc"].shape == (2, 4)
    assert not list(path.parent.glob(".vd2-scope-*.tmp"))


def test_fluorescence_full_protocol_two_h5_files_and_no_od(tmp_path, monkeypatch):
    import h5py
    import numpy as np
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web" / "backend"))
    direct = import_module("vd2_direct_recording")
    from vd2_measurement_protocol import Vd2MeasurementProtocol
    from vd2_project_manifest import MANIFEST_NAME, Vd2ProjectManifest, load_manifest
    from vd2_sequence_processing import process_saved_sequence, retire_source_his
    lamp = FlashLamp("fake")
    lamp._gate = gate = FakeGate()
    state = dict(time_range="1 us", state="RUNNING", phase="live", prepared=True,
                 accelerator_sync=True, trigger_rate_hz=5, camera_backend="dcam")
    config = json.dumps(dict(time_range="1 us", rate_hz=5, phase="BRUIT", ccd_trigger="external",
                             dark_checkout=False, dg_trigger_source=1, delays={"a":"1","e":"2"},
                             kymera_device="test/optics/kymera",
                             camera={"exposure_ms":10,"mcp_gain":25, "serial":"test-camera",
                                     "streak_head_arm_readbacks":{"MCP":"MCP 0","GMD":"GMD N"},
                                     "ccd_verified_properties":{"TRIGGER TIMES":1}},
                             optics={"wavelength_nm":500,"grating":1,"active_input_slit_um":None,
                                     "exit_mirror":"Front","lines_per_mm":150}))
    coord = SimpleNamespace(GetState=lambda: json.dumps(state), StartPhase=lambda phase: config,
                            PhaseConfiguration=lambda: config, StopLive=lambda: None)
    ccd = SimpleNamespace(BufferSequence=lambda n: setattr(ccd, "n", n))
    axes = ('[Camera],CameraName="test"\r\n', ((450., 500., 550., 600.), "mock", (0, 3)),
            np.asarray([0., .1, .2], dtype="<f4"), {"original_first_us":0, "id":"test", "source_sha256":"test"})
    monkeypatch.setattr(direct, "recording_axes", lambda _: axes)
    monkeypatch.setattr(direct, "_sequence_frames", lambda camera, _, checkpoint: (
        (1000000 + i * 200000, i, np.full((3,4), 40000+i, dtype="<u2")) for i in range(camera.n)))
    def capture(req, update, record, verify):
        return direct.record_direct_phase(req, coord, ccd, update, record, verify, flash_lamp=lamp)
    treatments = []
    protocol = Vd2MeasurementProtocol(lambda: None, direct_recording=capture,
        artifact_journal=Vd2ProjectManifest(), sequence_processor=process_saved_sequence,
        artifact_finalizer=retire_source_his, auto_treatment=lambda *args: treatments.append(args))
    ref = "none"
    for mode, stem, count in [("FLUORESCENCE_BRUIT","BRUIT",10), ("FLUORESCENCE","FLUORESCENCE",25)]:
        protocol.start(phase=mode, frames_per_his=count, output_root=str(tmp_path), run_name="sample", reuse_bruit=ref)
        protocol.wait(8)
        assert protocol.status()["status"] == "completed", protocol.status()["error"]
        manifest = load_manifest(tmp_path / MANIFEST_NAME)
        ref = manifest["samples"]["sample"]["bruit_reference"]
        artifact = manifest["artifacts"][protocol.status()["artifact_id"]]
        assert artifact["measurement_type"] == "fluorescence"
        with h5py.File(tmp_path / "sample" / (stem + ".h5")) as h5:
            meta = h5["metadata"].attrs
            assert meta["manifest_project_id"] == manifest["project_id"]
            assert meta["manifest_artifact_id"] == artifact["id"]
            assert json.loads(meta["machine_before"]) == artifact["machine_before"]
            assert json.loads(meta["machine_after"]) == artifact["machine_after"]
            assert meta["kymera_device"] == "test/optics/kymera"
            assert meta["time_range"] == "1 us"
            assert json.loads(meta["kymera_settings"]) == json.loads(config)["optics"]
            assert json.loads(meta["streak_camera_settings"]) == json.loads(config)["camera"]
            assert json.loads(meta["streak_control_values"])["mcp_gain"] == 25
            assert h5["raw_data"].shape[0] == count
            assert np.all(h5["raw_data"][-1] == 40000 + count - 1)
            assert h5["metadata"].attrs["trigger_rate_hz"] == 5
            assert h5["metadata"].attrs["measurement_type"] == "fluorescence"
            if stem == "FLUORESCENCE":
                assert h5["metadata"].attrs["bruit_reference"] == ref
                assert np.all(h5["fluorescence/mean"][:] == 40012.)
                assert np.all(h5["fluorescence/bruit_mean"][:] == 40004.5)
                assert np.all(h5["fluorescence/corrected"][:] == 7.5)
                dat = tmp_path / "sample_500nm_G1_Blaze300_1us_X25_fluo.dat"
                assert protocol.status()["dat_paths"]["fluorescence"] == str(dat)
                table = np.loadtxt(dat)
                assert np.array_equal(table[0, 1:], h5["timedelays"][:])
                assert np.array_equal(table[1:, 0], h5["wavelengths"][:])
                assert np.all(table[1:, 1:] == 7.5)
                from treatment_service import TreatmentDataService
                reader = TreatmentDataService()
                assert np.all(reader._read_od_dat(dat)["data"] == 7.5)
                preview = reader.get_selection_view({"active_data_type": "DAT", "dat_preview_path": str(dat)})
                assert preview["kinetics"]["y"] == [7.5] * 3
                assert preview["kinetics"]["time_scale"] == "us"
                assert preview["file_info"]["signal_unit"] == "counts"
                assert preview["spectrum"]["y"] == [7.5] * 4
    assert not treatments and "ARM" not in gate.events


def test_10_hz_bruit_stops_live_and_fires_external_clock_with_lamp_blocked(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web" / "backend"))
    direct = import_module("vd2_direct_recording")
    lamp = FlashLamp("fake")
    lamp._gate = gate = FakeGate()
    configuration = json.dumps({"rate_hz": 10, "dark_checkout": False, "time_range": "1 us"})

    def arm(source):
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
        GetState=lambda: json.dumps({
            "state": "RUNNING", "phase": "live", "prepared": True, "time_range": "1 us",
            "values": {"streak_mode": "Operate"},
        }),
        StopLive=lambda: gate.events.append("StopLive"), ArmPaired=arm, FirePaired=fire,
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
