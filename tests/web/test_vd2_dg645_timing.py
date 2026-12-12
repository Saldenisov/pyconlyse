"""Exact operator calibration and software-only VD2 timing integration."""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from DeviceServers.instruments.dg645.vd2_timing import CONFIG_PATH, recall9_snapshot
from flask import Flask, jsonify
from tests.web.test_pump_probe_vd2_api import vd2_api_module as api
from vd2_dg645_timing import apply_timing, timing_for_range, verify_timing
from vd2_measurement_protocol import Vd2MeasurementProtocol

CALIBRATION = [
    ("1 ns", "2.2077265"), ("2 ns", "2.2077259"), ("5 ns", "2.207714"),
    ("10 ns", "2.207696"), ("20 ns", "2.207683"), ("50 ns", "2.20759"),
    ("100 ns", "2.20752"), ("200 ns", "2.20749"), ("500 ns", "2.20715"),
    ("1 us", "2.2065"), ("2 us", "2.2054"), ("5 us", "2.202"),
    ("10 us", "2.197"), ("20 us", "2.185"), ("50 us", "2.15"),
    ("100 us", "2.05"), ("200 us", "1.85"), ("500 us", "1.4"),
    ("1 ms", "0.85"), ("2 ms", "0"),
]
MANUAL_A = (0, Decimal("0.0021914"))
INITIAL_E = (0, Decimal("0.0022065"))
DELAY_QUERIES = [("scpi_query", "DLAY? 2"), ("scpi_query", "DLAY? 6")]


def test_output_roles_preserve_operator_mapping_without_guessing_gate_parameters():
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    assert config["output_roles"] == {
        "AB": "pre-pulse", "CD": "main flashlamp pulse",
        "EF": "streak-camera trigger", "GH": "gate; operator parameters pending",
    }
    calibration = config["timing_calibration"]
    assert calibration["gates"] == "not supplied; preserve existing settings"
    assert calibration["delay_e_by_time_range"] == dict(CALIBRATION)


def test_saved_baseline_evidence_is_distinct_from_waveform_calibration():
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    evidence = config["memory_programming"]
    assert evidence["memory_readback_verified"] is True
    assert evidence["physical_waveform_verified"] is False
    assert config["verified_on_hardware"] is False
    assert evidence["automatic_slot_save"] is False
    assert evidence["calibrated_ranges_read_back"] == len(CALIBRATION)
    before_path = CONFIG_PATH.with_name(evidence["backup_file"])
    before = json.loads(before_path.read_text(encoding="utf-8"))
    verified = recall9_snapshot()
    assert before.keys() == verified.keys()
    assert verified["DLAY?2"] == "0,+0.002041700000"
    assert verified["DLAY?6"] == "0,+0.002206500000"
    assert verified["BURM?"] == "0"
    assert {key for key in before if before[key] != verified[key]} == {
        "DLAY?1", "DLAY?2", "DLAY?6",
    }
    assert verified["*IDN?"] == evidence["instrument_idn"]
    assert config["timing_calibration"]["delay_a"] == "2.0417"


class Generator:
    def __init__(self, events=None):
        self.commands = []
        self.events = self.commands if events is None else events
        self.delays = {
            2: MANUAL_A,
            3: (2, Decimal("0.0000016")),
            4: (2, Decimal("0.0000136")),
            5: (4, Decimal("0.0000016")),
            6: INITIAL_E,
            7: (6, Decimal("0.00005")),
            8: (0, Decimal("0.00017")),
            9: (8, Decimal("0.00005")),
        }
        self.timeout_at = None
        self.commit_timed_out_write = True
        self.readbacks = {}
        self.burst = "0"
        self.completion = "1"

    def set_timeout_millis(self, _value):
        pass

    def command_inout(self, command, value=None):
        self.commands.append((command, value))
        if self.events is not self.commands:
            self.events.append((command, value))
        timed_out = value == self.timeout_at
        if command == "scpi_write" and (not timed_out or self.commit_timed_out_write):
            channel, reference, seconds = value.removeprefix("DLAY ").split(",")
            self.delays[int(channel)] = (int(reference), Decimal(seconds))
        if timed_out:
            raise TimeoutError("DG645 reply timed out")
        if command == "scpi_write":
            return None
        assert command == "scpi_query"
        if value == "*OPC?":
            return self.completion
        if value == "BURM?":
            return self.burst
        query, raw_channel = value.split()
        assert query == "DLAY?"
        channel = int(raw_channel)
        reference, seconds = self.delays[channel]
        return self.readbacks.get(channel, f"{reference},{seconds}")


@pytest.mark.parametrize(("label", "expected_e"), CALIBRATION)
def test_exact_e_calibration_preserves_manual_a_and_gates(label, expected_e):
    profile = timing_for_range(label)
    assert profile.delay_e_ms == Decimal(expected_e)
    seconds = Decimal(expected_e).scaleb(-3)
    expected_command = f"DLAY 6,0,{seconds:f}"
    assert profile.as_dict() == {
        "time_range": label, "reference": "T0", "delay_unit": "ms",
        "delay_a": "manual", "delay_e": expected_e,
        "commands": [expected_command], "gates": "unchanged",
    }
    generator = Generator()
    before = dict(generator.delays)

    apply_timing(generator, profile)

    assert generator.delays == {**before, 6: (0, seconds)}
    assert generator.commands == [
        ("scpi_write", expected_command), ("scpi_query", "*OPC?"), *DELAY_QUERIES,
    ]


@pytest.mark.parametrize(("alias", "label"), [
    ("1ns", "1 ns"), ("1 µs", "1 us"), ("1 μs", "1 us"),
    ("1000 ns", "1 us"), ("0.5 us", "500 ns"), ("2.0 ms", "2 ms"),
])
def test_only_exact_equivalent_time_ranges_are_normalized(alias, label):
    assert timing_for_range(alias) == timing_for_range(label)


@pytest.mark.parametrize(
    "value", ["0.5 ns", "3 us", "1", "nan ms", "-1 us", "2 s", "1 us;*SAV 9"],
)
def test_missing_or_unsupported_calibration_is_rejected_without_interpolation(value):
    with pytest.raises(ValueError):
        timing_for_range(value)


@pytest.mark.parametrize(("channel", "raw"), [
    (2, "2,0.0020417"), (2, "0,NaN"), (2, "0,Infinity"), (2, ""), (2, "0,0,0"),
    (6, "0,0.002206500010"), (6, "2,0.0022065"), (6, "0,-0.0022065"),
])
def test_wrong_reference_precision_or_malformed_readback_is_not_verified(channel, raw):
    generator = Generator()
    generator.readbacks[channel] = raw
    with pytest.raises(RuntimeError, match=f"channel {channel} timing unverified"):
        verify_timing(generator, timing_for_range("1 us"))
    expected_queries = DELAY_QUERIES[:1] if channel == 2 else DELAY_QUERIES
    assert generator.commands == expected_queries


@pytest.mark.parametrize("raw", ["0,0.002206499995", "0,0.002206500005"])
def test_e_readback_accepts_the_five_picosecond_resolution(raw):
    generator = Generator()
    generator.readbacks[6] = raw

    verified = verify_timing(generator, timing_for_range("1 us"))

    assert verified == {2: float(MANUAL_A[1]), 6: float(raw.split(",")[1])}
    assert generator.commands == DELAY_QUERIES


@pytest.mark.parametrize("timeout_on", ["write", "completion", "readback"])
def test_uncertain_timing_write_is_not_replayed_or_saved(timeout_on):
    generator = Generator()
    profile = timing_for_range("1 ns")
    commands = [
        ("scpi_write", "DLAY 6,0,0.0022077265"),
        ("scpi_query", "*OPC?"),
        *DELAY_QUERIES,
    ]
    command_count = {"write": 1, "completion": 2, "readback": 4}[timeout_on]
    generator.timeout_at = commands[command_count - 1][1]

    with pytest.raises(TimeoutError, match="DG645 reply timed out"):
        apply_timing(generator, profile)

    assert generator.delays[6] == (0, Decimal("0.0022077265"))
    assert generator.delays[2] == MANUAL_A
    assert generator.commands == commands[:command_count]


def test_unacknowledged_timing_command_stops_before_readback():
    generator = Generator()
    generator.completion = "0"

    with pytest.raises(RuntimeError, match="did not confirm timing command completion"):
        apply_timing(generator, timing_for_range("1 ns"))

    assert generator.commands == [
        ("scpi_write", "DLAY 6,0,0.0022077265"), ("scpi_query", "*OPC?"),
    ]


@pytest.fixture
def timing_rig(monkeypatch):
    events = []
    generator = Generator(events)
    values = {
        "time_range": "1 us", "streak_mode": "Operate", "connected": True,
        "application_running": True, "remoteex_status": "idle",
        "camera_only_application": True,
    }
    native_readback = {"acquisition": "idle", "time_range": None}

    class Streak:
        def set_timeout_millis(self, _value):
            pass

        def state(self):
            return "ON"

        def read_attribute(self, name):
            return SimpleNamespace(value=values[name])

        def write_attribute(self, name, value):
            events.append((name, value))
            values[name] = value

        def command_inout(self, command, arg=None):
            events.append((command, arg))
            if command == "StartRemoteEx":
                values["connected"] = True
                return None
            if command == "StartApplication":
                # Model the legacy camera server's Recall 9 before HPD-TA starts.
                snapshot = recall9_snapshot()
                for channel in generator.delays:
                    reference, seconds = snapshot[f"DLAY?{channel}"].split(",")
                    generator.delays[channel] = (int(reference), Decimal(seconds))
                generator.burst = snapshot["BURM?"]
                values.update(
                    application_running=True, time_range="1 us", streak_mode="Operate",
                )
                return None
            if command in {"StartLive", "AcquireSingle"}:
                return None
            assert command == "ExecuteRaw"
            if arg == "AcqStatus()":
                return f"0,AcqStatus,{native_readback['acquisition']}"
            if arg == "DevParamGet(TD,Time Range)":
                raw_range = native_readback["time_range"]
                if raw_range is None:
                    raw_range = values["time_range"]
                return f"0,DevParamGet,{raw_range}"
            assert arg == "DevParamGet(TD,Mode)"
            return f"0,DevParamGet,{values['streak_mode']}"

    streak = Streak()
    devices = {api.DG645_DEVICE: generator, api.STREAK_DEVICE: streak}
    monkeypatch.setattr(api, "_proxy", lambda: streak)
    monkeypatch.setattr(api, "DeviceProxy", devices.__getitem__)
    monkeypatch.setattr(api, "VD2_CAMERA_ONLY", False)
    monkeypatch.setattr(api, "VD2_COORDINATOR_DEVICE", "")
    monkeypatch.setattr(api, "_snapshot", lambda _: {"values": dict(values)})
    monkeypatch.setattr(api, "_alignment_axes", None)
    idle_protocol = SimpleNamespace(status=lambda: {"status": "idle"})
    monkeypatch.setattr(api, "_measurement_protocol", idle_protocol)
    monkeypatch.setattr(api, "require_http_hardware", lambda **_: None)
    monkeypatch.delenv("PYCONLYSE_PRODUCTION", raising=False)
    monkeypatch.delenv("PYCONLYSE_ENFORCE_DEVICE_AUTH", raising=False)
    app = Flask(__name__)
    app.register_blueprint(api.pump_probe_vd2_api)
    return SimpleNamespace(
        client=app.test_client(), generator=generator, streak=streak,
        values=values, events=events, native_readback=native_readback,
    )


@pytest.mark.parametrize("camera_only", [False, True])
def test_time_range_change_applies_e_after_native_readback(
    timing_rig, monkeypatch, camera_only,
):
    monkeypatch.setattr(api, "VD2_CAMERA_ONLY", camera_only)
    before = dict(timing_rig.generator.delays)

    response = timing_rig.client.post(
        "/api/pump-probe-vd2/parameter/time_range", json={"value": "2 µs"},
    )

    assert response.status_code == 200, response.get_json()
    assert timing_rig.events == [
        ("ExecuteRaw", "AcqStatus()"),
        ("time_range", "2 us"),
        ("ExecuteRaw", "DevParamGet(TD,Time Range)"),
        ("scpi_write", "DLAY 6,0,0.0022054"),
        ("scpi_query", "*OPC?"),
        *DELAY_QUERIES,
    ]
    assert timing_rig.generator.delays == {**before, 6: (0, Decimal("0.0022054"))}


def test_time_range_authorization_requires_exact_e_before_dispatch(
    timing_rig, monkeypatch,
):
    calls = []

    def deny(**kwargs):
        calls.append(kwargs)
        return jsonify({"success": False}), 428

    monkeypatch.setattr(api, "require_http_hardware", deny)
    monkeypatch.setattr(api, "_proxy", lambda: pytest.fail("Denied camera access"))
    monkeypatch.setattr(api, "DeviceProxy", lambda _: pytest.fail("Denied Tango proxy"))
    response = timing_rig.client.post(
        "/api/pump-probe-vd2/parameter/time_range", json={"value": "2 ms"},
    )

    assert response.status_code == 428
    assert calls == [{
        "action": "parameter.time_range.write",
        "targets": [
            {"device": api.STREAK_DEVICE, "command": "write_attribute:time_range"},
            {"device": api.DG645_DEVICE, "command": "scpi_write"},
        ],
        "args": {
            "name": "time_range", "value": "2 ms",
            "dg645_timing": {
                "time_range": "2 ms", "reference": "T0", "delay_unit": "ms",
                "delay_a": "manual", "delay_e": "0",
                "commands": ["DLAY 6,0,0.000"], "gates": "unchanged",
            },
        },
        "route_id": "vd2.parameter",
        "wrapper_fields": {"value"},
    }]
    assert timing_rig.events == timing_rig.generator.commands == []


def test_uncalibrated_range_is_rejected_before_camera_or_generator_write(timing_rig):
    response = timing_rig.client.post(
        "/api/pump-probe-vd2/parameter/time_range", json={"value": "0.5 ns"},
    )
    assert response.status_code == 400
    assert timing_rig.events == timing_rig.generator.commands == []


@pytest.mark.parametrize(("readback", "error"), [
    ("2 us", "readback mismatch"), ("0.5 ns", "readback unverified"),
])
def test_wrong_camera_range_does_not_apply_dg645_profile(timing_rig, readback, error):
    timing_rig.native_readback["time_range"] = readback
    response = timing_rig.client.post(
        "/api/pump-probe-vd2/parameter/time_range", json={"value": "1 ns"},
    )
    assert response.status_code == 503
    assert error in response.get_json()["error"]
    assert timing_rig.events == [
        ("ExecuteRaw", "AcqStatus()"),
        ("time_range", "1 ns"),
        ("ExecuteRaw", "DevParamGet(TD,Time Range)"),
    ]
    assert timing_rig.generator.commands == []


def test_acquisition_is_blocked_after_unverified_sweep_timing(timing_rig):
    timing_rig.generator.timeout_at = "DLAY 6,0,0.0022077265"
    timing_rig.generator.commit_timed_out_write = False
    response = timing_rig.client.post(
        "/api/pump-probe-vd2/parameter/time_range", json={"value": "1 ns"},
    )
    assert response.status_code == 503
    assert "timing unverified" in response.get_json()["error"]
    assert timing_rig.values["time_range"] == "1 ns"
    assert timing_rig.generator.delays[6] == INITIAL_E
    assert timing_rig.generator.commands == [
        ("scpi_write", "DLAY 6,0,0.0022077265"),
    ]

    timing_rig.events.clear()
    timing_rig.generator.commands.clear()
    response = timing_rig.client.post("/api/pump-probe-vd2/command/AcquireSingle")
    assert response.status_code == 503
    assert "channel 6 timing unverified" in response.get_json()["error"]
    assert timing_rig.events == [
        ("ExecuteRaw", "DevParamGet(TD,Mode)"),
        ("ExecuteRaw", "DevParamGet(TD,Time Range)"),
        ("scpi_query", "BURM?"),
        *DELAY_QUERIES,
    ]


def test_focus_live_does_not_require_sweep_calibration_or_touch_generator(timing_rig):
    timing_rig.values.update(streak_mode="Focus", time_range="0.5 ns")
    response = timing_rig.client.post("/api/pump-probe-vd2/command/StartLive")
    assert response.status_code == 200
    assert timing_rig.events == [
        ("ExecuteRaw", "DevParamGet(TD,Mode)"), ("StartLive", None),
    ]
    assert timing_rig.generator.commands == []


@pytest.mark.parametrize("burst", ["1", "NaN"])
def test_operate_acquisition_blocks_enabled_or_unknown_burst(timing_rig, burst):
    timing_rig.generator.burst = burst
    response = timing_rig.client.post("/api/pump-probe-vd2/command/AcquireSingle")
    assert response.status_code == 503
    assert "burst mode is not verified OFF" in response.get_json()["error"]
    assert ("AcquireSingle", None) not in timing_rig.events
    assert timing_rig.generator.commands == [("scpi_query", "BURM?")]


@pytest.mark.parametrize("cached_status", ["busy", "idle"])
def test_timing_change_while_acquiring_is_rejected(timing_rig, cached_status):
    timing_rig.values["remoteex_status"] = cached_status
    timing_rig.native_readback["acquisition"] = "busy,Acquire"

    response = timing_rig.client.post(
        "/api/pump-probe-vd2/parameter/time_range", json={"value": "2 us"},
    )

    assert response.status_code == 503
    expected_events = [] if cached_status == "busy" else [("ExecuteRaw", "AcqStatus()")]
    assert timing_rig.events == expected_events
    assert timing_rig.generator.commands == []


@pytest.fixture
def legacy_startup(timing_rig, monkeypatch):
    timing_rig.values.update(
        connected=False, application_running=False,
        time_range="20 us", streak_mode="Focus",
    )
    timing_rig.generator.delays[6] = (0, Decimal("0"))
    monkeypatch.setattr(api, "_prepare_kymera_for_vd2", lambda *_: None)
    monkeypatch.setattr(api, "_live_average_readback", None)
    return timing_rig


def test_startup_applies_e_after_recall_without_rewriting_recalled_a(legacy_startup):
    steps = []
    assert legacy_startup.generator.delays[2] == MANUAL_A

    result = api._start_vd2_optics(legacy_startup.streak, steps)

    assert result["values"]["time_range"] == "1 us"
    assert legacy_startup.generator.delays[2] == (0, Decimal("0.0020417"))
    assert legacy_startup.generator.delays[6] == INITIAL_E
    assert legacy_startup.events == [
        ("StartRemoteEx", None),
        ("StartApplication", None),
        ("ExecuteRaw", "DevParamGet(TD,Time Range)"),
        ("scpi_write", "DLAY 6,0,0.0022065"),
        ("scpi_query", "*OPC?"),
        *DELAY_QUERIES,
    ]
    assert any(step["step"] == "DG645 calibrated timing" for step in steps)
    assert steps[-1]["step"] == "VD2 optical profile"


@pytest.mark.parametrize("failure", ["write timeout", "readback mismatch"])
def test_startup_does_not_report_ready_with_unverified_timing(legacy_startup, failure):
    steps = []
    generator = legacy_startup.generator
    expected_commands = [("scpi_write", "DLAY 6,0,0.0022065")]
    if failure == "write timeout":
        generator.timeout_at = "DLAY 6,0,0.0022065"
    else:
        generator.readbacks[6] = "0,0.0022064"
        expected_commands += [("scpi_query", "*OPC?"), *DELAY_QUERIES]

    with pytest.raises(RuntimeError, match="timing unverified"):
        api._start_vd2_optics(legacy_startup.streak, steps)

    assert generator.commands == expected_commands
    assert not any(step["step"] == "VD2 optical profile" for step in steps)
    assert steps[-1]["step"] == "DG645 calibrated timing"
    assert steps[-1]["status"] == "failed"


def test_his_protocol_worker_cannot_start_with_wrong_calibrated_timing(
    timing_rig, monkeypatch, tmp_path,
):
    protocol = Vd2MeasurementProtocol(lambda: timing_rig.streak)
    monkeypatch.setattr(
        protocol, "start", lambda **_: pytest.fail("No worker with unverified timing"),
    )
    monkeypatch.setattr(api, "_measurement_protocol", protocol)
    timing_rig.generator.delays[6] = (0, Decimal("0.123"))
    response = timing_rig.client.post("/api/pump-probe-vd2/protocol/start", json={
        "phase": "BASE", "frames_per_his": 2,
        "output_root": str(tmp_path), "run_name": "calibration-test",
    })
    assert response.status_code == 503
    assert "timing unverified" in response.get_json()["error"]
    assert timing_rig.generator.commands == [("scpi_query", "BURM?"), *DELAY_QUERIES]
