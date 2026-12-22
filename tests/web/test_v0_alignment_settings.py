import sys
import time
from pathlib import Path
from threading import Lock, RLock
from types import SimpleNamespace

import numpy as np
import pytest
from flask import Blueprint, Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web" / "backend"))
import pump_probe_v0_alignment as alignment
from pump_probe_v0_alignment_vi import AXES, SupervisionAxisSearch


def test_search_converges_on_the_tested_grid_and_keeps_other_channels():
    position = [0.0, -0.5]
    trials = []

    def move(coordinates):
        assert coordinates[1] == -0.5
        assert abs(coordinates[0]) <= 0.1
        position[:] = coordinates

    best, result = alignment.maximize(
        position, [(-15, 15), (-0.5, -0.5)],
        lambda _reference=None: (13 - 500 * (position[0] - 0.075) ** 2, 0.015),
        move, lambda *trial: trials.append(trial),
    )
    assert best == position == [0.075, -0.5]
    assert result["final_mod"] == pytest.approx(13)
    assert [trial[1] for trial in trials] == [0.05, -0.05, 0.075, 0.025]


def test_band_score_excludes_outside_spectrum_and_does_not_rectify_noise():
    axis = np.arange(600, 711, dtype=float)
    signal = np.full(axis.shape, 3.0)
    signal[(axis >= 650) & (axis <= 690)] = -0.002
    assert alignment.band_mean(axis, signal) == pytest.approx(-2)
    signal[50:61] = np.nan
    assert alignment.band_mean(axis, signal) is None
    with pytest.raises(ValueError, match="must cover"):
        alignment.band_mean(axis[:70], signal[:70])


@pytest.mark.parametrize(("score", "reference", "seconds", "cycles"), [
    (10.6, (10.0, 0.01), 1.0, 5),
    (10.1, (10.0, 0.12), 2.0, 10),
])
def test_search_averages_distinct_cycles_after_each_step(monkeypatch, score, reference, seconds, cycles):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(alignment.time, "monotonic", lambda: clock.now)
    axis = tuple(range(630, 711))
    data = [score / 1000] * len(axis)
    hardware = object.__new__(alignment.AlignmentHardware)
    hardware.axis = None
    hardware.stop = SimpleNamespace(wait=lambda delay: setattr(clock, "now", clock.now + delay))
    hardware.require_reference_position = lambda: None
    hardware.faraday_closed = lambda: False
    hardware.live_cycle = lambda: (int((clock.now + 1e-8) * 5), axis, data)
    estimate = hardware.measure(reference)
    assert estimate[0] == pytest.approx(score)
    assert hardware.last_measurement["averaging_s"] >= seconds
    assert hardware.last_measurement["cycles"] == cycles
    assert alignment._gain(estimate, reference) == (seconds == 1.0)


def test_preset_keeps_latest_previous_day_and_supervision(tmp_path):
    repo = alignment.Presets(tmp_path / "settings.sqlite3")
    channels = [{"id": 7, "name": "Dip1", "value": 0.0}]
    vi = {"Focale": {"value": 50.0, "unit": "A"}}
    old = repo.save(channels, supervision=vi, day="2025-12-09")
    earlier = repo.save(channels, supervision=vi, day="2026-12-08")
    today = repo.save(channels, supervision=vi, day="2026-12-09")
    latest = repo.save(channels, supervision=vi, day="2026-12-09")
    assert repo.latest(day="2026-12-09") == latest
    assert repo.latest(day="2026-12-09", previous=True) == earlier
    assert [point["id"] for point in repo.history()] == [latest["id"], today["id"], earlier["id"], old["id"]]
    assert repo.get(old["id"]) == old
    assert repo.get("0" * 32) is None


def test_search_refuses_to_move_the_stage_to_a_distant_reference():
    motion = SimpleNamespace(
        _lock=RLock(), _running=False, _control_mode_locked=lambda: "tango",
        _tango_motion_target_locked=lambda: ("mock", 3, 1),
        _read_tango_motion=lambda _target: (41.9785, 0.0, {"delay_line_state": "ON"}, ""),
        _move_owis_axis_locked=lambda *_: pytest.fail("A distant target must not move hardware"),
    )
    hardware = object.__new__(alignment.AlignmentHardware)
    hardware.api = SimpleNamespace(_emulator=motion)
    hardware.stop = SimpleNamespace(is_set=lambda: False)
    hardware.reference_mm = alignment.REFERENCE_MM
    with pytest.raises(ValueError, match="maximum alignment travel is 3 mm"):
        hardware.position_for_search()


def test_current_settling_waits_for_the_target_setpoint():
    hardware = object.__new__(alignment.AlignmentHardware)
    waits = []
    hardware.stop = SimpleNamespace(is_set=lambda: False, wait=waits.append)
    channel = {"id": 1, "name": "T1-1", "on": True, "value": 3.92,
               "measured": 3.97, "low": -15, "high": 15}
    hardware.channels = [channel]
    hardware.known = [3.97]
    readbacks = iter([[channel], [{**channel, "value": 3.97}]])
    hardware.read = lambda: next(readbacks)
    assert hardware.settle((0, 3.92))[0]["value"] == 3.97
    assert waits == [0.2]

    hardware.read = lambda: [{**channel, "value": 4.02}]
    with pytest.raises(RuntimeError, match="changed outside this operation"):
        hardware.settle((0, 3.92))


def test_supervision_saves_native_setpoints_and_rejects_stale_values():
    rows = [{"label": "Phase HF / Laser", "unit": "°",
             "consigne": {"bank": "C8", "index": 0}, "lecture": {"bank": "C1", "index": 0}},
            {"label": "Correcteur H2", "unit": "A", "consigne": {"bank": "C6", "index": 0}},
            {"label": "Correcteur V2", "unit": "A", "consigne": {"bank": "C6", "index": 1}},
            {"label": "Correcteur H1", "unit": "A", "consigne": {"bank": "C6", "index": 2}}]
    bank = {"stale": False, "data": [162.0], "error": {"status": False, "code": 0}}
    correctors = {**bank, "data": [-0.7, -0.1, 0.0]}
    data = {"server_state": "ON", "snapshot": {"publications": {
        "C8": bank, "C1": {"data": [66.0]}, "C6": correctors,
    }}}
    assert alignment.supervision_values(data, rows) == {
        "Phase HF / Laser": {"value": 162.0, "unit": "°"},
        "HD (H2)": {"value": -0.7, "unit": "A"}, "VD (V2)": {"value": -0.1, "unit": "A"},
    }
    bank["stale"] = True
    with pytest.raises(ValueError, match="stale"):
        alignment.supervision_values(data, rows)


def test_web_save_search_and_restore_on_simulated_devices(tmp_path, monkeypatch):
    pulse_log = []
    current_log = []
    stage_log = []
    values = {1: 3.97, 7: 0.0, 9: 9.55}
    faraday = SimpleNamespace(closed=True)

    class ITest:
        def state(self):
            return "ON"

        def read_attributes(self, names):
            props = {
                "ids": [1, 7, 9], "names": ["T1-1", "Dip1", "Dip2"], "states": [1, 1, 1],
                "currents_setpoint": list(values.values()), "currents_meas": list(values.values()),
                "current_limits": [-15, 15] * 3,
            }
            return [SimpleNamespace(value=props[name]) for name in names]

        def command_inout(self, name, args):
            assert name == "set_current"
            slot, value = args
            current_log.append((slot, value))
            values[slot] = value

    class DAQ:
        def command_inout(self, name, args):
            if name == "read_digital_input":
                assert args == "Faraday Cup Status"
                return int(faraday.closed)
            assert name == "write_digital_output" and args[0] == "Faraday Cup"
            pulse_log.append(args[1])
            if args[1] == "0":
                faraday.closed = not faraday.closed

    class Camera:
        def __init__(self):
            self._lock = RLock()
            self._real_time = False
            self._running = False
            self._tango_stop_event = None
            self._tango_done_event = SimpleNamespace(is_set=lambda: True)
            self._andor_error = ""
            self._last_spectra = {"background_available": True}
            self._hardware_config = {"andor_device": "mock", "owis_aggregator_device": "stage"}
            self.position = -31.9785
            self._settings = {"real_zero_ps": -530.1}
            self._quality_cycles = []
            self._spectrometer_frames = 0
            self._wavelengths = np.arange(630, 711)
            self._live_od = []

        def _control_mode_locked(self):
            return "tango"

        def hardware_config(self):
            return self._hardware_config

        def set_real_time(self, enabled):
            self._real_time = enabled

        def _sync_locked(self):
            self._spectrometer_frames += 3
            self._quality_cycles[:] = [{"id": str(self._spectrometer_frames), "frame": self._spectrometer_frames}]
            score = 0.0 if faraday.closed else 0.013 - 0.5 * (values[7] - 0.075) ** 2
            self._live_od = [score] * len(self._wavelengths)

        def _tango_motion_target_locked(self):
            return "mock", 1, 2

        def _read_tango_motion(self, target):
            return self.position, 0.0, {"delay_line_state": "ON"}, ""

        def _move_owis_axis_locked(self, axis, position):
            assert axis == 1
            stage_log.append(position)
            self.position = position

    monkeypatch.setenv("PYCONLYSE_V0_EXPERIMENT_STATE_DB", str(tmp_path / "settings.sqlite3"))
    monkeypatch.setattr(alignment, "CYCLES", 2)
    monkeypatch.setattr(alignment, "AVERAGE_SECONDS", 0.2)
    monkeypatch.setattr(alignment, "EXTENDED_AVERAGE_SECONDS", 0.4)
    monkeypatch.setattr(alignment, "_v0_slots", lambda: {1})
    monkeypatch.setattr(alignment, "read_supervision", lambda: {"Focale": {"value": 50, "unit": "A"}})
    monkeypatch.setattr(alignment, "_day", lambda: "2026-12-08")
    devices = {alignment.DEVICE: ITest(), alignment.DAQ: DAQ()}
    api = SimpleNamespace(
        pump_probe_v0_api=Blueprint("v0", __name__),
        _emulator=Camera(), EXPERIMENT_MUTATION_LOCK=Lock(),
        _tango_proxy=lambda name, **_: devices[name],
        _v0_targets=lambda _config, _action: [{"device": "mock", "command": "start_grabbing"}],
        MM_PER_PS=0.074948115, STAGE_MIN_MM=-700, STAGE_MAX_MM=100,
        require_http_hardware=lambda *_args, **_kwargs: None,
    )
    alignment.bind(api)
    app = Flask(__name__)
    app.register_blueprint(api.pump_probe_v0_api)
    client = app.test_client()
    path = "/alignment/settings"

    def finished():
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            data = client.get(path).json
            if data["job"]["status"] != "running":
                return data
            time.sleep(0.02)
        pytest.fail("Simulated alignment did not finish")

    saved = client.post(path, json={"action": "save"}).json["saved"]
    assert saved["supervision"]["Focale"]["value"] == 50
    assert [channel["id"] for channel in saved["currents"]] == [1, 7]
    assert current_log == pulse_log == []
    monkeypatch.setattr(alignment, "_day", lambda: "2026-12-09")
    assert client.post(path, json={"action": "search", "preset_id": saved["id"]}).status_code == 202
    outcome = finished()
    assert outcome["job"]["status"] == "completed", outcome
    assert outcome["job"]["faraday"] == "closed"
    assert pulse_log == ["1", "0", "1", "0"]
    assert values[7] == pytest.approx(0.075)
    assert stage_log == [-30.0]
    assert api._emulator._real_time
    assert len(outcome["job"]["comparisons"]) == 8
    assert outcome["job"]["origin"] == {"T1-1": 3.97, "Dip1": 0.0, "Focale": 50}
    dipole_trials = [trial for trial in outcome["job"]["comparisons"] if trial["channel"] == "Dip1"]
    assert dipole_trials
    assert all(trial["point"]["Dip1"] == trial["current_a"] for trial in dipole_trials)
    assert all(trial["point"]["Focale"] == 50 for trial in dipole_trials)
    assert outcome["latest"]["day"] == "2026-12-09"
    assert client.post(path, json={"action": "restore", "preset_id": saved["id"]}).status_code == 202
    assert finished()["job"]["status"] == "completed"
    assert values[7] == 0.0
    assert pulse_log == ["1", "0", "1", "0"]
    history = client.get(f"{path}/history").json["presets"]
    assert [entry["day"] for entry in history] == ["2026-12-09", "2026-12-08"]
    assert client.post(path, json={"action": "restore", "preset_id": history[0]["id"]}).status_code == 202
    assert finished()["job"]["status"] == "completed"
    assert values[7] == pytest.approx(0.075)


def test_vi_search_compares_fine_steps_and_reapplies_the_improvement():
    axis = object.__new__(SupervisionAxisSearch)
    axis.values = dict.fromkeys(AXES, 50.0)
    axis.values.update({"HD (H2)": -0.7, "VD (V2)": -0.1})
    phase = "Phase HF / Laser"
    initial = axis.values.copy()
    trials = []

    def step(name, direction):
        size = {"Focus": 0.1, phase: 1.0}.get(name, 0.01)
        axis.values[name] = round(axis.values[name] + direction * size, 4)
        return direction * size

    def measure(_reference=None):
        return (10.0 - (axis.values[phase] - 51.0)**2
                - 3000 * (axis.values["HD (H2)"] + 0.71)**2, 0.01)

    axis.step = step
    score = axis.optimize(measure(), measure, alignment._gain, lambda *trial: trials.append(trial))
    assert axis.values == {**initial, phase: 51.0, "HD (H2)": -0.71}
    assert score == pytest.approx((10.0, 0.01))
    assert len(trials) == 8
