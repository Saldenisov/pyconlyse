"""Pending camera replies belong only to the active local acquisition context."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
from threading import Event
import zlib

import numpy as np
import pytest

BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"
sys.path.insert(0, str(BACKEND))
import pump_probe_v0_api as api
from pump_probe_v0_phase import LEGACY_CLASSIFIER
from DeviceServers.cameras.andor.v0_live_triplets import LIVE_TRIPLET_ATTR, LiveTriplets, decode_live_triplet


class Camera:
    def __init__(self):
        self.commands = []
        self.next_order = 11
        self.ready = set()
        rows = [[500, 600], [10, 20], [20, 40], [30, 40], [40, 60]]
        self.payload = repr(zlib.compress(np.asarray(rows, dtype=np.float32).tobytes()))

    def state(self):
        return "ON"

    def read_attribute(self, name):
        assert name == "wavelengths_axis"
        return SimpleNamespace(value=[500, 600])

    def command_inout(self, name, argument=None):
        self.commands.append((name, argument))
        if name == "start_grabbing":
            return None
        if name == "register_order":
            assert argument == [api.SPECTROMETER_BURST]
            order = self.next_order
            self.next_order += 1
            return order
        if name == "is_order_ready":
            return argument in self.ready
        if name == "give_order":
            assert argument in self.ready
            return self.payload
        pytest.fail(f"Unexpected camera command: {name}")


@pytest.fixture
def acquisition(monkeypatch):
    monkeypatch.setattr(api, "PIXELS", 2)
    controller = api.PumpProbeV0Controller()
    controller._settings["point_count"] = 2
    controller._hardware_config["control_mode"] = "tango"
    controller._reset_locked()
    camera = Camera()
    monkeypatch.setattr(api, "_tango_proxy", lambda *_args, **_kwargs: camera)
    return controller, camera


def sample_state(controller):
    return deepcopy((controller._wavelengths, controller._last_spectra,
                     controller._spectrometer_frames, controller._current_index,
                     controller._heatmap, controller._live_od))


def test_published_triplet_discards_partial_batches_across_sdk_gaps():
    publisher = LiveTriplets()
    wavelengths = [500, 600]
    frames = np.asarray([
        [[70, 72], [70, 80]], [[80, 84], [70, 80]], [[10, 12], [20, 20]],
    ], dtype=np.float32)
    assert publisher.accept(0, frames[:2], wavelengths) is None
    assert decode_live_triplet(publisher.packet) is None
    assert publisher.accept(3, frames[:1], wavelengths) is None
    result = publisher.accept(4, frames[1:], wavelengths)
    token, axis, triplet = decode_live_triplet(result)
    assert token == (publisher.epoch, 1)
    np.testing.assert_array_equal(axis, wavelengths)
    np.testing.assert_array_equal(triplet, frames)


def test_live_reads_latest_published_triplet_while_owis_is_blocked(acquisition, monkeypatch):
    controller, legacy_camera = acquisition
    publisher = LiveTriplets()
    wavelength = [500, 600]
    frames = np.asarray([
        [[70, 72], [70, 80]], [[80, 84], [70, 80]], [[10, 12], [20, 20]],
    ], dtype=np.float32)
    entered, finish = Event(), Event()

    def blocked_readback(_target):
        entered.set()
        assert finish.wait(3)
        return 2.0, 3.0, {"sample_stage_readback_valid": True}, ""

    camera = SimpleNamespace(
        get_attribute_list=lambda: [LIVE_TRIPLET_ATTR],
        state=lambda: "RUNNING",
        read_attribute=lambda attr: SimpleNamespace(value=publisher.packet),
        command_inout=lambda *args: pytest.fail(f"Published live read sent command {args}"),
    )
    monkeypatch.setattr(api, "_tango_proxy", lambda *_args, **_kwargs: camera)
    monkeypatch.setattr(controller, "_read_tango_motion", blocked_readback)
    monkeypatch.setattr(controller, "_load_tango_profile_locked",
                        lambda: {"background_level": 100, "commissioned": True,
                                 "classifier_version": LEGACY_CLASSIFIER})
    controller._real_time = True
    publisher.accept(0, frames, wavelength)
    try:
        state = controller.state(advance_active=True)
        assert entered.wait(1)
        assert state["spectrometer_frames"] == 3
        assert state["spectra"]["background_available"] is True
        assert controller.state(advance_active=True)["spectrometer_frames"] == 3
        publisher.accept(3, frames, wavelength)
        assert controller.state(advance_active=True)["spectrometer_frames"] == 6
        assert not legacy_camera.commands
        worker = controller._live_motion_refresh
    finally:
        finish.set()
    worker.join(1)
    state = controller.state(advance_active=True)
    assert state["sample_position_mm"] == 3.0
    assert state["tango_motion"]["sample_stage_readback_valid"] is True


def test_web_starts_in_tango_and_rejects_emulator_configuration(monkeypatch):
    from flask import Flask

    controller = api._emulator
    monkeypatch.setattr(api, "_tango_proxy",
                        lambda *_a, **_kw: pytest.fail("Starting or configuring Web must not command hardware"))
    monkeypatch.setattr(controller, "_read_tango_motion_state_locked", lambda state: state)
    app = Flask(__name__)
    app.register_blueprint(api.pump_probe_v0_api)
    with app.test_client() as client:
        state = client.get("/api/pump-probe-v0/state").get_json()
        assert state["control_mode"] == "tango"
        assert state["real_time"] is False
        assert all(value is None for value in state["spectra"]["signal"])
        for path, payload in (
            ("config", {"control_mode": "emulator"}),
            ("hardware-config", {"hardware_config": {"control_mode": "emulator"}}),
        ):
            reply = client.post(f"/api/pump-probe-v0/{path}", json=payload)
            assert reply.status_code == 400
            assert reply.get_json()["error"] == "V0 Web requires Tango hardware"
        assert client.get("/api/pump-probe-v0/hardware-config").get_json()["hardware_config"]["control_mode"] == "tango"


@pytest.mark.parametrize("action", ["stop", "realtime_off"])
def test_stop_or_realtime_off_discards_order_and_late_reply(acquisition, action):
    controller, camera = acquisition
    controller._running = action == "stop"
    controller._real_time = action == "realtime_off"
    controller.state(advance_active=True)
    old_order = controller._andor_order
    assert old_order == 11
    camera.ready.add(old_order)
    calls = list(camera.commands)

    if action == "stop":
        controller.set_running(False)
    else:
        controller.set_real_time(False)

    assert controller._andor_order is None
    assert camera.commands == calls  # Invalidation sends no remote cancellation.
    paused = sample_state(controller)
    controller.state(advance_active=True)
    assert sample_state(controller) == paused
    assert camera.commands == calls

    controller.set_real_time(True)
    assert controller._andor_order == 12
    controller.state(advance_active=True)
    assert sample_state(controller) == paused
    assert ("give_order", old_order) not in camera.commands
    assert ("is_order_ready", old_order) not in camera.commands[len(calls):]


@pytest.mark.parametrize("action", ["reset_locked", "reset", "configure"])
def test_reset_or_configure_cannot_reuse_order_at_new_scan_context(acquisition, action):
    controller, camera = acquisition
    controller._real_time = True
    controller.state(advance_active=True)
    old_order = controller._andor_order
    camera.ready.add(old_order)
    calls = list(camera.commands)

    if action == "reset_locked":
        with controller._lock:
            controller._reset_locked()
    elif action == "reset":
        controller.reset()
    else:
        controller.configure({"point_count": 2, "delay_step_ps": 2,
                              "hardware_config": {"andor_device": "test/camera/new"}})
        assert controller._delays == [-25.0, -23.0]

    assert controller._andor_order is None
    assert camera.commands == calls
    new_context = sample_state(controller)
    if not controller._real_time:
        controller.set_real_time(True)
    else:
        controller.state(advance_active=True)
    assert controller._andor_order == 12
    assert sample_state(controller) == new_context
    assert ("give_order", old_order) not in camera.commands
    assert ("is_order_ready", old_order) not in camera.commands[len(calls):]


def test_active_context_retains_pending_order_and_commits_its_complete_reply(acquisition):
    controller, camera = acquisition
    controller._real_time = True
    controller.state(advance_active=True)
    pending = controller._andor_order
    unchanged = sample_state(controller)

    controller.state(advance_active=True)
    assert controller._andor_order == pending
    assert sample_state(controller) == unchanged
    assert sum(command == "register_order" for command, _ in camera.commands) == 1

    camera.ready.add(pending)
    controller.state(advance_active=True)
    assert controller._andor_order is None
    assert controller._wavelengths == [500.0, 600.0]
    assert controller._last_spectra["reference"] == [20.0, 30.0]
    assert controller._last_spectra["signal"] == [30.0, 50.0]
    assert controller._spectrometer_frames == 2
    assert controller._current_index == 0
    assert camera.commands[-1] == ("give_order", pending)


def test_live_od_uses_the_dark_and_light_phases_on_both_detector_tracks(acquisition, monkeypatch):
    controller, camera = acquisition
    monkeypatch.setattr(controller, "_load_tango_profile_locked",
                        lambda: {"background_level": 80, "commissioned": True,
                                 "classifier_version": LEGACY_CLASSIFIER})
    rows = [[500, 600], [60, 5], [110, 30], [10, 10], [10, 10], [110, 15], [110, 30]]
    camera.payload = repr(zlib.compress(np.asarray(rows, dtype=np.float32).tobytes()))

    controller._live_od = [1.0, 2.0]
    assert controller.set_real_time(True)["live_od"] == [None, None]
    camera.ready.add(controller._andor_order)
    state = controller.state(advance_active=True)

    assert state["spectra"]["background"] == [10, 10]
    assert state["spectra"]["reference"] == [110, 30]
    assert state["spectra"]["signal"] == [110, 30]
    assert state["spectra"]["sample_detector"] == {
        "background": [10, 10], "with_electrons": [60, 5], "without_electrons": [110, 15],
    }
    assert state["live_od"][0] == pytest.approx(np.log10(2))
    assert state["live_od"][1] is None
    assert state["spectrometer_frames"] == 3
    assert all(value is None for row in state["heatmap"] for value in row)

    controller.state(advance_active=True)
    camera.ready.add(controller._andor_order)
    # No dark frame: do not keep displaying OD from the preceding cycle.
    rows[3:5] = [[60, 5], [110, 30]]
    camera.payload = repr(zlib.compress(np.asarray(rows, dtype=np.float32).tobytes()))
    state = controller.state(advance_active=True)
    assert state["live_od"] == [None, None]
    assert state["spectra"]["background_available"] is False
    assert "sample_detector" not in state["spectra"]
    assert state["spectra"]["phase_status"] == "No unique dark frame in the trigger cycle"


def test_passive_state_preserves_active_pending_context_without_camera_poll(acquisition):
    controller, camera = acquisition
    controller._real_time = True
    controller.state(advance_active=True)
    pending = controller._andor_order
    calls = list(camera.commands)
    controller.state()
    assert controller._andor_order == pending
    assert camera.commands == calls


def test_realtime_off_during_run_keeps_run_active_but_replaces_its_order(acquisition):
    controller, camera = acquisition
    controller._running = True
    controller._real_time = True
    controller.state(advance_active=True)
    old_order = controller._andor_order
    camera.ready.add(old_order)
    calls = list(camera.commands)

    controller.set_real_time(False)
    assert controller._running is True
    assert controller._real_time is False
    assert controller._andor_order is None
    assert camera.commands == calls
    current_point = sample_state(controller)

    controller.state(advance_active=True)
    assert controller._andor_order == 12
    assert sample_state(controller) == current_point
    assert ("give_order", old_order) not in camera.commands
