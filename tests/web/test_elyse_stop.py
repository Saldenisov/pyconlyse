"""No equipment access. Simulated SuperVision, iTest, operator and clock."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from werkzeug.security import generate_password_hash

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
import elyse_stop as stop
import elyse_stop_api as api


class Sim:
    def __init__(self):
        self.now = 0
        self.commands = []
        self.eps = {52: True, 45: True, 49: False}
        for on, off in stop.STAGES.values():
            self.eps.update({on: True, off: False})
        self.bias = 0
        self.state = dict(target=8.3, volts=8.3, supply_off=False, eps=self.eps,
                          magnets={**dict.fromkeys(stop.MAGNETS, 0), "C6[8]": 0, "C6[0]": 1.2},
                          magnet_sequences=(1, 1), water_ok=True)
        self.feedback = SimpleNamespace(read=lambda: self.state)
        self.targets = {11: 0.06, 24: -0.02}
        self.prompts = []
        self.job = stop.Sequence(self, lambda *_: None, lambda: None, self.confirm, self.sleep, lambda: self.now)

    def preflight(self):
        pass

    def sleep(self, duration):
        self.now += duration

    def confirm(self, prompt, message, read):
        read()
        self.prompts.append(prompt)

    def send(self, op, check):
        check()
        self.commands.append((op, self.now))
        if op == "ht_voltage.decrease":
            self.state["target"] -= 0.1
            self.state["volts"] = self.state["target"] + self.bias
        elif op == "modulator_impulse.stop":
            self.eps[52] = False
        elif op == "alimentation_ht.stop":
            self.eps.update({45: False, 49: True})
            self.state.update(supply_off=True, volts=0.0047)
        elif op == "magnets.zero":
            for key in stop.MAGNETS:
                if key != stop.FOCALE:
                    assert abs(self.state["magnets"][key]) <= 1.000001
                    self.state["magnets"][key] = 0
            self.state["magnet_sequences"] = (2, 2)
        elif op == "magnets.direct.3.decrease_large":
            self.state["magnets"]["C6[0]"] -= 1
        elif op == "magnets.deviated.0.increase_large":
            self.state["magnets"]["C7[6]"] += 1
        elif op == "magnets.direct.1.decrease_large":
            self.state["magnets"][stop.FOCALE] = max(0, self.state["magnets"][stop.FOCALE] - 10)
        else:
            on, off = stop.STAGES[op]
            self.eps.update({on: False, off: True})

    def currents(self):
        return {k: (v, v) for k, v in self.targets.items()}

    def write(self, slot, value):
        assert value == 0 and self.targets[slot] != 0
        self.commands.append((f"slot {slot}", self.now))
        self.targets[slot] = value


def test_shutdown_targets_match_alignment_and_exclude_phase_and_reserve():
    workspace = Path(__file__).resolve().parents[2] / "web/frontend/src/elyseSupervisionWorkspace.json"
    lines = json.loads(workspace.read_text(encoding="utf-8"))["lines"]
    expected = {}
    for line, definition in lines.items():
        for row in definition["rows"]:
            c = row["consigne"]
            key = f"{c['bank'][:2]}[{c['index']}]"
            if key in {"C8[5]", "C6[8]"}:
                continue
            assert (key == stop.FOCALE) == (row["label"] == "Focale")
            expected[key] = f"{line}.{row['index']}"
    assert len(expected) == 18 and expected == stop.MAGNETS
    assert "magnets.direct.1.increase_large" not in stop.OPERATIONS


def test_order_timing_and_idempotence():
    s = Sim()
    s.job.run()
    assert s.prompts == ["pulses", "cooling"]
    assert s.commands[:3] == [("ht_voltage.decrease", i) for i in range(3)]
    assert [op for op, _ in s.commands[3:]] == [
        "modulator_impulse.stop", "alimentation_ht.stop", "slot 11", "slot 24", "magnets.direct.3.decrease_large",
        "magnets.zero", "relays_ht.stop", "focales.stop", "prema.stop", "chauffage.stop",
        "cooling.stop", "modulator.general.stop"]
    assert s.commands[-2][1] - s.commands[-3][1] == 300
    s.commands.clear()
    assert "Already stopped" in s.job.run()
    assert not s.commands


def test_no_raising_low_target():
    s = Sim()
    s.state.update(target=7.6, volts=7.6)
    s.job.run()
    assert s.commands[0][0] == "modulator_impulse.stop"


@pytest.mark.parametrize("op", (*stop.STOP_OPERATIONS, "magnets.direct.3.decrease_large"))
def test_missing_feedback_never_replays_or_advances(op):
    s = Sim()
    def dispatch(key, check):
        if key == op:
            s.commands.append((key, s.now))
        else:
            Sim.send(s, key, check)
    s.send = dispatch
    with pytest.raises(RuntimeError):
        s.job.run()
    assert s.commands[-1][0] == op and sum(key == op for key, _ in s.commands) == 1


def test_unaffected_magnet_blocks_following_commands():
    s = Sim()
    s.state["magnets"]["C6[8]"] = 1
    with pytest.raises(RuntimeError, match="H5"):
        s.job.run()
    assert s.commands[-1][0] == "slot 24"


def test_stable_offset_allows_one_trim_then_checks_voltage_again():
    s = Sim()
    s.bias = 0.1
    s.job.run()
    assert s.state["target"] == pytest.approx(7.9)
    assert s.commands[3:5] == [("ht_voltage.decrease", 18), ("modulator_impulse.stop", 19)]


@pytest.mark.parametrize("target,reading", [(8, 8.2), (7.9, 8.1), (8, -0.5)])
def test_never_trim_other_setpoints_or_measurements(target, reading):
    s = Sim()
    s.state.update(target=target, volts=reading)
    with pytest.raises(RuntimeError, match=f"measured {reading:.1f} kV"):
        s.job.run()
    assert not s.commands


def test_trim_does_not_authorize_stop_if_readback_stays_high():
    s = Sim()
    s.state.update(target=8, volts=8.1)
    s.bias = 0.2
    with pytest.raises(RuntimeError, match="7.9 kV · measured 8.1 kV"):
        s.job.run()
    assert s.commands == [("ht_voltage.decrease", 15)]


def test_averaging_lag_does_not_trigger_extra_step():
    s = Sim()
    s.state.update(target=8, volts=8.1)
    def read():
        if s.now >= 3 and not s.state["supply_off"]:
            s.state["volts"] = 8
        return s.state
    s.feedback.read = read
    s.job.run()
    assert s.commands[0] == ("modulator_impulse.stop", 3)


def test_both_polarities_focale_and_final_zero():
    s = Sim()
    s.state["magnets"].update({"C7[6]": -2.4, "C7[5]": 25})
    s.job.run()
    assert [op for op, _ in s.commands if op.startswith("magnets.")] == [
        "magnets.direct.3.decrease_large", "magnets.direct.1.decrease_large", "magnets.deviated.0.increase_large",
        "magnets.direct.1.decrease_large", "magnets.deviated.0.increase_large",
        "magnets.direct.1.decrease_large", "magnets.zero"]


def test_zero_event_required_even_at_zero_and_waits_for_both_banks():
    s = Sim()
    s.state["magnets"]["C6[0]"] = 0
    def dispatch(key, check):
        Sim.send(s, key, check)
        if key == "magnets.zero":
            s.state["magnet_sequences"] = (2, 1)
    s.send = dispatch
    with pytest.raises(RuntimeError, match="Aimant 0 V"):
        s.job.run()
    assert s.commands[-1][0] == "magnets.zero"


@pytest.mark.parametrize("toggle_works", [True, False])
def test_x1_switched_once_and_next_step_checked(toggle_works):
    s = Sim()
    s.state["magnets"]["C6[0]"] = 2.4
    toggle = "magnets.direct.3.range"
    def dispatch(key, check):
        if key == toggle:
            s.commands.append((key, s.now))
        elif key == "magnets.direct.3.decrease_large" and not (
                toggle_works and any(k == toggle for k, _ in s.commands)):
            s.commands.append((key, s.now))
            s.state["magnets"]["C6[0]"] -= 0.1
        else:
            Sim.send(s, key, check)
    s.send = dispatch
    if toggle_works:
        s.job.run()
    else:
        with pytest.raises(RuntimeError, match="unexpected step"):
            s.job.run()
        assert s.commands[-1][0] == "magnets.direct.3.decrease_large"
    assert sum(k == toggle for k, _ in s.commands) == 1


def test_itest_targets_issued_together_then_wait_for_actual_currents():
    s = Sim()
    s.targets = {11: 9.7, 24: -2.0}
    s.currents = lambda: {k: (v, v if s.now >= 10 else 1.0) for k, v in s.targets.items()}
    s.job.run()
    assert s.commands[5:7] == [("slot 11", 3), ("slot 24", 3)]
    assert s.commands[7][1] >= 10


def test_stuck_itest_readback_never_allows_elyse_or_relay_commands():
    s = Sim()
    s.currents = lambda: {k: (v, 0.1) for k, v in s.targets.items()}
    with pytest.raises(RuntimeError, match="iTest readback"):
        s.job.run()
    assert s.commands[-1][0] == "slot 24"


def test_cooling_loss_stops_countdown():
    s = Sim()
    def read():
        s.state["water_ok"] = s.now < 200
        return s.state
    s.feedback.read = read
    with pytest.raises(RuntimeError, match="FLUIDES"):
        s.job.run()
    assert s.commands[-1][0] == "chauffage.stop"


def test_cancel_before_ht():
    s = Sim()
    def cancel(*args):
        raise RuntimeError("cancelled")
    s.job.confirm = cancel
    with pytest.raises(RuntimeError, match="cancelled"):
        s.job.run()
    assert s.commands[-1][0] == "modulator_impulse.stop"


def test_stale_bank_prevents_execution():
    with pytest.raises(RuntimeError, match="EPS"):
        stop.Feedback().parse({"server_state": "ON", "snapshot": {"publications": {"EPS": {"stale": True}}}})


def test_real_worker_with_simulated_hardware_and_confirmations(tmp_path, monkeypatch):
    import time
    app = Flask(__name__, instance_path=str(tmp_path))
    state = api.StopJob(tmp_path / "workflow.sqlite3")
    sim = Sim()
    monkeypatch.setattr(api, "Hardware", lambda: sim)
    monkeypatch.setattr(api, "Sequence", lambda *args: stop.Sequence(*args, sleep=sim.sleep, clock=lambda: sim.now))
    with app.app_context():
        state.start("", "tester", "owner")
    job = state.snapshot()["job_id"]

    def wait(key, value):
        deadline = time.monotonic() + 4
        while state.snapshot().get(key) != value:
            assert time.monotonic() < deadline, state.snapshot()
            time.sleep(0.01)

    try:
        for gate in ("pulses", "cooling"):
            wait("prompt", gate)
            with pytest.raises(ValueError):
                state.respond(job, gate, "other")
            state.respond(job, gate, "owner")
        wait("status", "completed")
        assert state.log.events()[-1]["kind"] == "completed"
        assert sim.commands[-1][0] == "modulator.general.stop"
        assert api.EXPERIMENT_MUTATION_LOCK.acquire(timeout=1)
        api.EXPERIMENT_MUTATION_LOCK.release()
    finally:
        state.cancelled.set()


def test_password_operator_origin_and_replay(tmp_path, monkeypatch):
    app = Flask(__name__, instance_path=str(tmp_path))
    digest = tmp_path / "pass.hash"
    digest.write_text(generate_password_hash("test-only"))
    app.config.update(TESTING=True, JWT_SECRET_KEY="x"*40, ELYSE_COMMAND_BACKEND="LABVIEW_VI",
                      ELYSE_STOP_HASH_FILE=digest, ACQ_LOCAL_CONSOLE_ENABLED=True,
                      ACQ_LOCAL_CONSOLE_ORIGIN="http://127.0.0.1:5000")
    JWTManager(app)
    app.register_blueprint(api.api)
    client = app.test_client()
    with app.app_context():
        def headers(user):
            return {"Origin": "http://127.0.0.1:5000", "Authorization": "Bearer " + create_access_token(identity=user)}
        admin, guest = headers("admin"), headers("other")
    launched = []
    monkeypatch.setattr(api, "Thread", lambda **kw: SimpleNamespace(start=lambda: launched.append(kw)))
    body = dict(action="start", confirmed=True, password="test-only", job_id="")
    def post(h, **changes):
        return client.post("/api/elyse/stop", base_url="http://127.0.0.1:5000", headers=h, json={**body, **changes})
    assert post(guest).status_code == 403
    assert post({**admin, "Origin": "http://wrong"}).status_code == 403
    assert post(admin, password="wrong").status_code == 403
    assert post(admin, confirmed=False).status_code == 400
    assert not launched
    try:
        result = post(admin)
        assert result.status_code == 202
        assert "test-only" not in result.text
        assert post(admin).status_code == 409
        assert len(launched) == 1
        state = app.extensions["elyse_stop"]
        assert "test-only" not in str(state.log.events())
        assert api.StopJob(state.log.path).snapshot()["status"] == "interrupted"
    finally:
        if launched:
            api.EXPERIMENT_MUTATION_LOCK.release()

