"""The VD2 refresh command already returns the state after instrument readback."""

import json
from unittest.mock import call

import pytest

from tests.web import test_vd2_preview_cache as preview_cache


rig = preview_cache.rig


@pytest.mark.parametrize("camera", ["RUNNING", "ON", "FAULT"])
def test_refresh_returns_instrument_snapshot_once_and_next_get_is_fresh(rig, camera):
    state = dict(rig.state, state=camera, phase="fault" if camera == "FAULT" else "live",
                 prepared=True, trigger_rate_hz=5, operating_mcp_gain=12, frames=25,
                 error="camera unavailable" if camera == "FAULT" else "",
                 values={"delay_a": 1.5, "delay_burst_mode": "On"})
    rig.coordinator.command_inout.side_effect = [json.dumps(state), json.dumps(dict(state, frames=26))]
    response = rig.client.post("/vd2/refresh")
    assert response.status_code == 200 and response.json["coordinator"] == state
    assert response.json["values"]["operating_mcp_gain"] == 12
    assert response.json["connected"] is (camera != "FAULT")
    rig.coordinator.command_inout.assert_called_once_with("RefreshInstrumentValues")
    assert rig.client.get("/vd2/state").json["coordinator"]["frames"] == 26
    assert rig.coordinator.command_inout.call_args_list == [call("RefreshInstrumentValues"), call("GetState")]


@pytest.mark.parametrize("old_reply", [None, "", "OK", "0", "{", "{}", '{"state": "ON"}', b"\xff", 0])
def test_refresh_legacy_acknowledgement_fetches_one_fresh_state(rig, old_reply):
    rig.coordinator.command_inout.side_effect = [old_reply, json.dumps(rig.state)]
    response = rig.client.post("/vd2/refresh")
    assert response.status_code == 200 and response.json["coordinator"] == rig.state
    assert rig.coordinator.command_inout.call_args_list == [call("RefreshInstrumentValues"), call("GetState")]


def test_refresh_does_not_hide_failed_instrument_command(rig):
    rig.coordinator.command_inout.side_effect = TimeoutError("no response from instrument")
    response = rig.client.post("/vd2/refresh")
    assert response.status_code == 503 and "no response" in response.json["error"]
    rig.coordinator.command_inout.assert_called_once_with("RefreshInstrumentValues")
