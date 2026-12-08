import copy
import json
from threading import RLock
from types import SimpleNamespace

import pytest

from web.backend import v0_acquisition_preparation as preparation


@pytest.fixture
def clock_rig(monkeypatch, tmp_path):
    settings = {"TSRC?": "5", "TRAT?": "1000", "BURM?": "1", "BURC?": "3"}
    events = []
    active = [False]
    counter = [0, 0]
    config = {"andor_device": "camera/v0/ccd", "spectrograph_device": "camera/v0/spectrograph",
              "dg645_device": "sync/v0/dg", "dg645_preflight_policy": "apply_recall_then_verify"}
    recall = {"recall_slot": 8, "snapshot": {"raw_queries": {
        "TSRC?": "1", "TRAT?": "1000", "BURM?": "1", "BURC?": "3"}}}

    class Generator:
        def state(self):
            return "ON"

        def command_inout(self, command, value):
            if command == "scpi_query":
                return settings[value]
            events.append(value)
            if value.startswith("*RCL"):
                settings.update(recall["snapshot"]["raw_queries"])
            else:
                register, argument = value.split()
                settings[register + "?"] = argument

    class Camera:
        def command_inout(self, command):
            if command == "V0Capabilities":
                return json.dumps({"configuration_fresh": True, "external_trigger": True,
                    "track_count": 2, "read_mode": "multi_track", "acquisition_active": active[0],
                    "acquisition_epoch": "epoch-1" if active[0] else None})
            events.append(command)
            active[0] = command == "start_grabbing"

    generator, camera = Generator(), Camera()
    controller = SimpleNamespace(_lock=RLock(), _hardware_config=config,
        hardware_config=lambda: dict(config), _read_daq_counter=lambda: counter.pop(0),
        _check_netio_output=lambda *a, **kw: {"label": "CCD power", "ok": True},
        _check_device=lambda label, *a, **kw: {"label": label, "ok": True})
    api = SimpleNamespace(_emulator=controller, V0_STARTER_DEVICE="tango/admin/everest",
        DEFAULT_DG645_RECALL_CONFIG="original", REQUIRED_NETIO_OUTPUTS=[{"key": "uv_vis"}],
        _tango_proxy=lambda name, **kw: camera if name == config["andor_device"] else generator,
        _load_dg645_recall_config=lambda path: copy.deepcopy(recall) if path == "original"
            else json.loads(preparation.Path(path).read_text()),
        _values_match=lambda expected, actual: float(expected) == float(actual),
        _json_ok=lambda label, detail, **kw: {"label": label, "detail": detail, "ok": True, **kw},
        _json_fail=lambda label, detail, **kw: {"label": label, "detail": str(detail), "ok": False, **kw})
    monkeypatch.setattr(preparation.time, "sleep", lambda _: None)
    monkeypatch.setattr(preparation.Path, "home", lambda: tmp_path)
    return api, settings, events, counter, active


def test_absent_external_pulses_use_verified_five_hz_after_camera_is_armed(clock_rig):
    api, settings, events, _, _ = clock_rig
    result = preparation.prepare_acquisition(api)
    assert all(check["ok"] for check in result)
    assert settings["TSRC?"] == "0"
    assert settings["TRAT?"] == "5"
    assert events.index("start_grabbing") < events.index("TRAT 5") < events.index("TSRC 0")
    assert result[-1]["external_pulses"] is False
    assert api._emulator._hardware_config["dg645_preflight_policy"] == "verify_only"
    events.clear()
    del api._emulator._prepared_camera_epoch
    api._emulator._hardware_config["dg645_preflight_policy"] = "apply_recall_then_verify"
    assert all(check["ok"] for check in preparation.prepare_acquisition(api))
    assert events == []


def test_present_elyse_pulses_keep_external_trigger(clock_rig):
    api, settings, events, counter, _ = clock_rig
    counter[:] = [10, 16]
    result = preparation.prepare_acquisition(api)
    assert result[-1]["external_pulses"] is True
    assert settings["TSRC?"] == "1"
    assert "TRAT 5" not in events


def test_unknown_active_camera_prevents_clock_changes(clock_rig):
    api, _, events, _, active = clock_rig
    active[0] = True
    result = preparation.prepare_acquisition(api)
    assert not result[-1]["ok"]
    assert events == []


def test_unknown_counter_returns_owned_clock_to_standby(clock_rig):
    api, settings, events, counter, _ = clock_rig
    counter.clear()
    result = preparation.prepare_acquisition(api)
    assert not result[-1]["ok"]
    assert settings["TSRC?"] == "5"
    assert events[-1] == "stop_grabbing"


@pytest.mark.parametrize("unready", ["Andor CCD", "Andor Shamrock", "DG645"])
def test_unready_dependency_blocks_arming_and_timing_writes(clock_rig, unready):
    api, _, events, _, _ = clock_rig
    checked = []

    def check(label, *args, **kwargs):
        checked.append(label)
        return {"label": label, "ok": label != unready}

    api._emulator._check_device = check
    result = preparation.prepare_acquisition(api, clock_ready=unready != "DG645")
    assert result[-1]["label"] == "V0 synchronization"
    assert result[-1]["ok"] is False
    assert events == []
    assert ("Andor Shamrock" in checked) == (unready != "Andor CCD")
