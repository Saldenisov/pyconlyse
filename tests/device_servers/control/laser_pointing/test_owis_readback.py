"""Readback across the PS90, aggregator and alignment command boundaries."""

from threading import Event
from types import SimpleNamespace

import pytest
from DeviceServers.control.laser_pointing.DS_LaserPointing import (
    AxisStopUnconfirmed,
    DS_LaserPointing,
)
from DeviceServers.motion.owis.DS_OWIS_Aggregator import DS_OWIS_Aggregator
from DeviceServers.motion.owis.DS_OWIS_PS90 import DS_OWIS_PS90
from tango import DevState


@pytest.fixture
def chain(monkeypatch):
    ps90 = object.__new__(DS_OWIS_PS90)
    aggregator = object.__new__(DS_OWIS_Aggregator)
    c = object.__new__(DS_LaserPointing)
    for device in (ps90, aggregator):
        device._state = DevState.ON
        device._delay_lines_parameters = {3: {"position": 42.0, "state": DevState.ON}}
        device.error = lambda *_: None
        device.info = lambda *_: None
    ps90.control_unit_id = 1
    ps90._get_axis_state_ps90 = lambda *_: (3, "")
    ps90._get_pos_ex_ps90 = lambda *_: (7.5, "")
    ps90._stop_axis_ps90 = lambda *_: (True, "")
    calls = []

    def call(command, axis):
        calls.append((command, axis))
        return getattr(ps90, command)(axis)

    proxy = SimpleNamespace(command_inout=call)
    aggregator._resolve_axis_proxy = lambda axis, **_: (proxy, axis, None)
    c._active_point = "point3"
    c.pid_groups = {}
    c.controller_rules = {"point3": {"TranslationStage1": [3, 42.0]}}
    c.ds_dict = {"TranslationStage1": "owis"}
    c._device_for_role = lambda _: aggregator
    monkeypatch.setitem(c._stop_and_verify_axis.__globals__, "sleep", lambda _: None)
    return c, aggregator, ps90, proxy, calls


@pytest.mark.parametrize(
    "failure",
    ["vendor", "vendor_status", "backend_denied", "aggregator_denied", "transport"],
)
def test_stale_42_cannot_supply_a_baseline_or_confirm_a_stop(chain, failure):
    c, aggregate, ps90, proxy, _ = chain
    if failure == "vendor":
        ps90._get_pos_ex_ps90 = lambda *_: (False, "communication error")
    elif failure == "vendor_status":
        ps90._get_axis_state_ps90 = lambda *_: (False, "communication error")
    elif failure == "backend_denied":
        ps90._state = DevState.STANDBY
    elif failure == "aggregator_denied":
        aggregate._state = DevState.STANDBY
    else:
        call = proxy.command_inout

        def timeout(command, axis):
            if command == "read_position_axis":
                raise TimeoutError("position timeout")
            return call(command, axis)

        proxy.command_inout = timeout

    with pytest.raises(RuntimeError, match="axis 3"):
        c._capture_alignment_state()
    with pytest.raises(AxisStopUnconfirmed, match="axis 3"):
        c._stop_and_verify_axis(aggregate, 3)
    with pytest.raises(AxisStopUnconfirmed):
        c._require_confirmed_axis_stop()
    if failure != "vendor_status":
        for device in (ps90, aggregate):
            assert device._delay_lines_parameters[3]["position"] == 42.0


def test_live_moving_controller_readback_replaces_old_cache_and_confirms_stop(chain):
    c, aggregate, ps90, _, calls = chain
    ps90._state = aggregate._state = DevState.MOVING
    snapshot = c._capture_alignment_state()
    assert snapshot["optics"]["TranslationStage1"]["position"] == 7.5
    assert calls == [("read_position_axis", 3), ("get_status_axis", 3)]
    calls.clear()
    c._stop_and_verify_axis(aggregate, 3)
    assert (
        calls
        == [("stop_axis", 3)] + [("get_status_axis", 3), ("read_position_axis", 3)] * 3
    )
    c._require_confirmed_axis_stop()


@pytest.mark.parametrize("value", [False, None, float("nan"), float("inf")])
@pytest.mark.parametrize("source", ["backend", "vendor"])
def test_invalid_readback_does_not_replace_position_cache(chain, value, source):
    _, aggregate, ps90, proxy, _ = chain
    if source == "backend":
        proxy.command_inout = lambda *_: value
    else:
        ps90._get_pos_ex_ps90 = lambda *_: (value, "")
    with pytest.raises(RuntimeError, match="position"):
        aggregate.read_position_axis(3)
    for device in (ps90, aggregate):
        assert device._delay_lines_parameters[3]["position"] == 42.0


@pytest.mark.parametrize("state", [None, False, 0.5, "invalid", DevState.FAULT])
def test_invalid_status_never_qualifies_as_stationary(chain, state):
    c, _, _, proxy, _ = chain
    proxy.command_inout = lambda command, axis: (
        state if command == "get_status_axis" else 42.0
    )
    with pytest.raises(RuntimeError, match="axis 3"):
        c._capture_alignment_state()


@pytest.mark.parametrize("position", [None, False, float("nan"), float("inf")])
def test_invalid_last_target_prevents_first_move_and_reference_acceptance(
    chain, position
):
    c, *_ = chain
    state = {
        "actuators": {"X": {"position": 5.0}},
        "optics": {
            "TranslationStage1": {
                "kind": "multi_axis",
                "axis": 3,
                "position": position,
            },
        },
    }
    c._search_stop = Event()
    c._search_stop.set()
    c._move_single_axis = lambda *_: pytest.fail("partial restore")
    with pytest.raises(ValueError, match="TranslationStage1 position"):
        c._restore_alignment_state(state, {})
    assert c._search_stop.is_set()
    assert c._alignment_state_mismatches(state, state) == [
        "TranslationStage1 position is unavailable"
    ]


def test_accepted_move_with_failed_refresh_is_stopped_once_and_reverified(chain):
    c, aggregate, ps90, _, calls = chain
    for device in (ps90, aggregate):
        device._delay_lines_parameters[3].update(limit_min=-50.0, limit_max=50.0)
    submitted = []
    ps90.move_axis_local = lambda args: submitted.append(args) or 0
    # Two diagnostic refreshes and the first independent read all fail.
    # The cache happens to contain the target, but the stage stopped at 7.5.
    readings = iter([(False, "read failed")] * 3 + [(7.5, "")] * 3)
    ps90._get_pos_ex_ps90 = lambda *_: next(readings)
    c._search_stop, c._search_pause = Event(), Event()
    config = c._normalise_search_config({"position_stable_reads": 1})
    with pytest.raises(RuntimeError, match="read failed"):
        c._move_multi_axis(aggregate, [3, 42.0], config)
    assert submitted == [[3, 42.0]]
    assert calls.count(("stop_axis", 3)) == 1
    assert calls[-6:] == [("get_status_axis", 3), ("read_position_axis", 3)] * 3
    assert aggregate._delay_lines_parameters[3]["position"] == 7.5
    c._require_confirmed_axis_stop()


@pytest.mark.parametrize("axis", [-1, 0, False, 2, None])
def test_restore_rejects_invalid_or_reassigned_axis_before_any_motion(chain, axis):
    c, *_ = chain
    state = {
        "actuators": {"X": {"position": 5.0}},
        "optics": {
            "TranslationStage1": {
                "kind": "multi_axis",
                "axis": axis,
                "position": 42.0,
            }
        },
    }
    c._move_single_axis = lambda *_: pytest.fail("partial restore")
    with pytest.raises(ValueError, match="axis"):
        c._restore_alignment_state(state, {})


def test_boolean_position_from_legacy_adapter_cannot_confirm_zero_or_stop(chain):
    c, aggregate, *_ = chain
    aggregate.read_position_axis = lambda _: False
    c._search_stop, c._search_pause = Event(), Event()
    config = c._normalise_search_config({"position_stable_reads": 1})
    with pytest.raises(RuntimeError, match="invalid position"):
        c._wait_for_axis_target(aggregate, 3, 0.0, config)
    with pytest.raises(AxisStopUnconfirmed, match="invalid position"):
        c._stop_and_verify_axis(aggregate, 3)
    with pytest.raises(AxisStopUnconfirmed):
        c._require_confirmed_axis_stop()
