"""Replay OWIS status and position streams without hardware or real delays."""

from threading import Barrier, Event, Lock

import pytest
from DeviceServers.control.laser_pointing.DS_LaserPointing import (
    AxisStopUnconfirmed,
    DS_LaserPointing,
    SearchCancelled,
)
from DeviceServers.control.laser_pointing.search_lifecycle import cancel_keep_current
from tango import DevState


class Axis:
    def __init__(self, readings=()):
        self.readings = iter(readings)
        self.trace = []

    def move_axis(self, command):
        self.trace.append(("move", command))
        return 0

    def stop_axis(self, axis):
        self.trace.append(("stop", axis))
        return 0

    def get_status_axis(self, axis):
        state, self.position = next(self.readings)
        self.trace.append(("state", state))
        return state

    def read_position_axis(self, axis):
        self.trace.append(("position", self.position))
        if isinstance(self.position, Exception):
            raise self.position
        return self.position


@pytest.fixture
def controller(monkeypatch):
    c = object.__new__(DS_LaserPointing)
    c._search_stop, c._search_pause, c._search_lock = Event(), Event(), Lock()
    c._search_thread = c._point_application_thread = None
    c._search_status = "running"
    c._search_progress = {}
    c._alignment_pending_reference = {}
    c.error = lambda *_: None
    c.delays = []
    c._interruptible_sleep = c.delays.append
    monkeypatch.setitem(c._stop_and_verify_axis.__globals__, "sleep", c.delays.append)
    return c


CONFIG = {
    "motion_timeout_s": 5.0,
    "motion_poll_s": 0.1,
    "position_tolerance": 0.05,
    "position_stable_reads": 2,
}


@pytest.mark.parametrize(
    "gap",
    [
        (DevState.FAULT, 15.0),
        (DevState.RUNNING, 15.0),
        ("UNKNOWN", 15.0),
        (DevState.MOVING, 15.0),
        (None, 15.0),
        (False, 15.0),
        (DevState.ON, float("nan")),
        (DevState.ON, 14.8),
        (DevState.ON, RuntimeError("API_DeviceTimedOut")),
    ],
)
def test_target_requires_consecutive_eligible_reads_without_resubmitting(
    controller, gap
):
    valid = (DevState.ON, 15.0)
    device = Axis([valid, gap, valid, valid])
    controller._move_multi_axis(device, (3, 15.0), CONFIG)
    assert device.trace[0] == ("move", [3.0, 15.0])
    assert [action for action, _ in device.trace[1:]] == ["state", "position"] * 4
    assert controller.delays == [0.1] * 3


def test_cancel_waits_for_three_eligible_stop_samples_before_recovery(controller):
    c = controller
    device = Axis(
        [
            (DevState.ON, 10.0),
            (DevState.MOVING, 10.0),
            (DevState.STANDBY, 10.0),
            (DevState.ON, 10.001),
            (DevState.OFF, 10.002),
        ]
    )
    c._interruptible_sleep = lambda _: c._search_stop.set()
    with pytest.raises(SearchCancelled):
        c._move_multi_axis(device, (3, 15.0), CONFIG)
    assert [action for action, _ in device.trace] == [
        "move",
        "state",
        "position",
        "stop",
    ] + ["state", "position"] * 4
    assert c.delays == [0.2] * 3
    c._require_confirmed_axis_stop()


@pytest.mark.parametrize("missing", [None, RuntimeError("API_DeviceTimedOut")])
def test_unconfirmed_stop_forbids_recovery_and_next_search(controller, missing):
    c = controller
    device = Axis([(DevState.ON, 2.0), (DevState.ON, missing)])
    c._search_stop.set()
    with pytest.raises(AxisStopUnconfirmed, match="axis 3"):
        c._stop_and_verify_axis(device, 3)
    c._move_single_axis = lambda *_: pytest.fail("unexpected recovery")
    with pytest.raises(AxisStopUnconfirmed):
        c._restore_alignment_state({"actuators": {"X": {"position": 0}}}, CONFIG)
    with pytest.raises(AxisStopUnconfirmed):
        c.start_automatic_search()
    assert c._search_stop.is_set()
    assert device.trace.count(("stop", 3)) == 1


def test_unstable_stop_expires_without_releasing_motion(controller, monkeypatch):
    c = controller
    times = iter((0.0, 0.0, 0.2, 0.4, 3.0))
    monkeypatch.setitem(
        c._stop_and_verify_axis.__globals__, "monotonic", lambda: next(times)
    )
    device = Axis([(DevState.ON, value) for value in (1.0, 1.01, 1.02)])
    with pytest.raises(AxisStopUnconfirmed, match="position did not settle"):
        c._stop_and_verify_axis(device, 3)
    assert c.delays == [0.2] * 3
    with pytest.raises(AxisStopUnconfirmed):
        c._require_confirmed_axis_stop()


def test_successful_parallel_stop_cannot_clear_another_devices_failure(controller):
    c = controller
    both_submitted, failed = Barrier(2), Event()
    good = Axis([(DevState.ON, 1.0)] * 3)
    bad = Axis([(DevState.ON, 2.0)] * 3)
    devices = {"one": bad, "two": good}
    c._device_for_role = devices.__getitem__

    def cancel(*_):
        both_submitted.wait(timeout=3)
        raise SearchCancelled()

    def reject(axis):
        bad.trace.append(("stop", axis))
        failed.set()
        return "rejected"

    def accept(axis):
        assert failed.wait(3)
        return Axis.stop_axis(good, axis)

    # Same axis number on distinct devices. Both motion commands have been sent.
    c._wait_for_axis_target = cancel
    bad.stop_axis, good.stop_axis = reject, accept
    with pytest.raises(AxisStopUnconfirmed, match="rejected"):
        c._move_working_optics([("one", [3, 1]), ("two", [3, 2])], CONFIG)
    assert c._unconfirmed_axis_stop == (bad, 3)
    with pytest.raises(AxisStopUnconfirmed):
        c._require_confirmed_axis_stop()
    del bad.stop_axis
    c._retry_axis_stop()
    assert c._unconfirmed_axis_stop is None
    assert bad.trace.count(("stop", 3)) == 2
    assert good.trace.count(("stop", 3)) == 1


def test_retry_retains_only_failed_axes_and_has_one_worker(controller):
    c = controller
    release, started = Event(), Event()
    valid = [(DevState.ON, 2.0)] * 3
    first = Axis([(DevState.ON, None)] * 2 + valid)
    second = Axis([(DevState.ON, None)] + valid)
    for device in (first, second):
        with pytest.raises(AxisStopUnconfirmed):
            c._stop_and_verify_axis(device, 3)

    def pause_retry(axis):
        started.set()
        assert release.wait(3)
        return Axis.stop_axis(first, axis)

    first.stop_axis = pause_retry
    assert c.cancel_automatic_search() == 0
    worker = c._point_application_thread
    try:
        assert started.wait(3)
        assert c.cancel_automatic_search() == -1
        assert c._point_application_thread is worker
        with pytest.raises(AxisStopUnconfirmed):
            c.start_automatic_search()
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive()
    assert c._unconfirmed_axis_stop == (first, 3)
    assert c._search_status == "axis stop unconfirmed"
    assert c.cancel_automatic_search() == 0
    c._point_application_thread.join(3)
    assert c._unconfirmed_axis_stop is None
    assert c._search_status == "cancelled; current alignment kept"
    assert first.trace.count(("stop", 3)) == 3
    assert second.trace.count(("stop", 3)) == 2


@pytest.mark.parametrize("failure", ["construct", "start"])
def test_failed_retry_launch_preserves_stop_interlock_and_allows_retry(
    controller, failure
):
    c = controller
    device = Axis([(DevState.ON, None)] + [(DevState.ON, 1.0)] * 3)
    with pytest.raises(AxisStopUnconfirmed) as error:
        c._stop_and_verify_axis(device, 3)
    c._publish_axis_stop_error(error.value)
    progress = c._search_progress

    class FailedThread:
        def __init__(self, **kwargs):
            if failure == "construct":
                raise RuntimeError("no thread available")

        def start(self):
            raise RuntimeError("no thread available")

    with pytest.raises(RuntimeError, match="no thread available"):
        cancel_keep_current(c, thread_factory=FailedThread)
    assert c._search_progress is progress
    assert c._search_status == "axis stop unconfirmed"
    assert c._point_application_thread is None
    with pytest.raises(AxisStopUnconfirmed):
        c._require_confirmed_axis_stop()
    assert c.cancel_automatic_search() == 0
    c._point_application_thread.join(3)
    assert c._unconfirmed_axis_stop is None
    assert device.trace.count(("stop", 3)) == 2


@pytest.mark.parametrize("as_exception", [False, True])
@pytest.mark.parametrize("outcome", ["arrived", "lost", "not_sent"])
def test_wrapped_dispatch_result_requires_independent_evidence(controller, as_exception, outcome):
    if outcome == "not_sent":
        message = "backend move_axis failed: PS90 motion not dispatched: count timeout"
    else:
        message = "backend move_axis failed: PS90 motion unconfirmed: PGO may have reached the controller"
    readings = [(DevState.ON, 15.0)] * 2
    if outcome == "lost":
        readings = [(DevState.ON, RuntimeError("position unavailable"))] * 2
    device = Axis(readings)

    def ambiguous(value):
        device.trace.append(("move", value))
        if as_exception:
            raise RuntimeError(message)
        return message

    device.move_axis = ambiguous
    if outcome == "arrived":
        controller._move_multi_axis(device, (3, 15.0), CONFIG)
        assert [action for action, _ in device.trace] == ["move"] + ["state", "position"] * 2
        controller._require_confirmed_axis_stop()
    elif outcome == "lost":
        with pytest.raises(AxisStopUnconfirmed):
            controller._move_multi_axis(device, (3, 15.0), CONFIG)
        with pytest.raises(AxisStopUnconfirmed):
            controller._move_multi_axis(device, (3, 15.0), CONFIG)
        assert [action for action, _ in device.trace] == [
            "move", "state", "position", "stop", "state", "position",
        ]
    else:
        with pytest.raises(RuntimeError, match="not dispatched"):
            controller._move_multi_axis(device, (3, 15.0), CONFIG)
        assert device.trace == [("move", [3.0, 15.0])]
