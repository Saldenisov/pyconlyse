"""Exercise the handoff from an active search to a completed alignment."""

from threading import Event, Lock, Thread
from types import SimpleNamespace

import pytest

from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing
from DeviceServers.control.laser_pointing.search_lifecycle import (
    _finish_search,
    cancel_keep_current,
    start_search,
    stop_and_restore,
)


@pytest.mark.parametrize("request_stop", [stop_and_restore, cancel_keep_current])
@pytest.mark.parametrize("converged", [True, False])
def test_pending_reference_belongs_to_worker_until_it_exits(request_stop, converged):
    published, resume = Event(), Event()
    c = object.__new__(DS_LaserPointing)
    c._search_lock = Lock()
    c._search_session_id, c._search_status = "search-1", "running"
    c._search_stop, c._search_pause = Event(), Event()
    c._search_initial_state = {"baseline": True}
    c._search_config = {"restore_point": ""}
    c._alignment_pending_reference = {}
    c._restore_on_cancel = request_stop is cancel_keep_current
    c._capture_alignment_state = lambda: {"active_point": "point3"}
    c._coupled_fast_alignment = lambda config: False
    c.controller_rules = {}
    c._record_alignment_event = lambda *a, **k: None
    c._persist_alignment_properties = lambda properties: None
    started, accepted, errors = [], [], []

    def push(name, encoded):
        if name == "alignment_pending_reference_json" and encoded != "{}":
            published.set()
            assert resume.wait(5)

    def accept(details):
        accepted.append(c._alignment_pending_reference["session_id"])
        c._alignment_pending_reference = {}
        return 1

    def finish():
        try:
            _finish_search(c, c._search_config, c._search_config, [], [], converged, False)
        except Exception as exc:
            errors.append(exc)

    def factory(**kwargs):
        return SimpleNamespace(start=lambda: started.append(kwargs), is_alive=lambda: True)

    c._push_alignment_value = push
    c._accept_pending_alignment_reference = accept
    worker = c._search_thread = Thread(target=finish, daemon=True)
    worker.start()
    try:
        assert published.wait(5), errors
        candidate = c._alignment_pending_reference
        assert request_stop(c, thread_factory=factory) == -1
        assert c._search_thread is worker and not started
        assert c._alignment_pending_reference is candidate and candidate["session_id"] == "search-1"
        assert c._restore_on_cancel is (request_stop is cancel_keep_current)
        assert not c._search_stop.is_set()
    finally:
        resume.set()
        worker.join(timeout=5)

    assert not worker.is_alive() and not errors
    if converged:
        assert accepted == ["search-1"] and c._search_status == "finished"
        assert not c._alignment_pending_reference
    else:
        assert not accepted
        assert request_stop(c, thread_factory=factory) == 0
        if request_stop is stop_and_restore:
            restore, = started
            assert restore["args"] == (c._search_initial_state, c._search_config)
            assert c._search_status == "restoring"
            assert request_stop(c, thread_factory=factory) == -1
            assert len(started) == 1
        else:
            assert not started and not c._alignment_pending_reference
            assert c._search_status == "cancelled; current alignment kept"


@pytest.fixture
def completed_search():
    c = object.__new__(DS_LaserPointing)
    c._search_lock = Lock()
    c._search_thread = Thread()
    c._search_stop, c._search_pause = Event(), Event()
    c._search_stop.set()
    c._search_pause.set()
    c._search_session_id, c._search_status = "previous", "awaiting acceptance"
    c._search_progress = {"phase": "not_converged"}
    c._restore_on_cancel = False
    c._search_initial_state, c._search_config = {}, {}
    c._alignment_pending_reference = {
        "session_id": "pending",
        "initial_state": {"active_point": "point3"},
        "search_config": {"restore_point": "point1"},
    }
    c.controller_rules = {}
    c._persist_alignment_properties = lambda properties: None
    c._push_alignment_value = lambda *args: None
    events = []
    c._record_alignment_event = lambda name, **details: events.append(name)
    return c, events


@pytest.mark.parametrize("failure", ["construct", "start"])
@pytest.mark.parametrize("retry", [stop_and_restore, cancel_keep_current])
def test_failed_restore_launch_preserves_pending_decision(completed_search, failure, retry):
    c, events = completed_search
    candidate, previous = c._alignment_pending_reference, c._search_thread
    progress = c._search_progress

    class FailedThread:
        def __init__(self, **kwargs):
            if failure == "construct":
                raise RuntimeError("no worker available")

        def start(self):
            raise RuntimeError("no worker available")

    with pytest.raises(RuntimeError, match="no worker available"):
        stop_and_restore(c, thread_factory=FailedThread)

    assert c._alignment_pending_reference is candidate and c._search_thread is previous
    assert c._search_status == "awaiting acceptance" and c._search_progress is progress
    assert c._search_session_id == "previous" and not c._restore_on_cancel
    assert c._search_stop.is_set() and c._search_pause.is_set()
    assert not events and not c._search_lock.locked()
    assert retry(c, thread_factory=Thread) == 0
    if retry is stop_and_restore:
        c._search_thread.join(3)
        assert not c._search_thread.is_alive()
        assert c._search_status == "cancelled and restored"
        assert c._active_point == "point3"
        assert c._search_session_id == "pending" and c._restore_on_cancel
        assert events == [
            "completed_alignment_rejected", "restore_started", "initial_state_restored"
        ]
    else:
        assert c._search_thread is previous
        assert events == ["completed_alignment_kept_without_reference"]
    assert not c._alignment_pending_reference


def test_duplicate_decision_cannot_claim_restore_during_start(completed_search):
    c, events = completed_search
    started = []

    def factory(**kwargs):
        def start():
            started.append(kwargs)
            for duplicate in (stop_and_restore, cancel_keep_current):
                assert duplicate(c, thread_factory=Thread) == -1

        return SimpleNamespace(start=start, is_alive=lambda: True)

    candidate = c._alignment_pending_reference
    assert stop_and_restore(c, thread_factory=factory) == 0
    assert c._alignment_pending_reference is candidate
    assert events == ["completed_alignment_rejected"]
    assert len(started) == 1
    assert started[0]["args"] == (candidate["initial_state"], candidate["search_config"])
    assert cancel_keep_current(c, thread_factory=Thread) == -1


def test_started_thread_cannot_dispatch_if_start_raises(completed_search):
    c, events = completed_search
    candidate = c._alignment_pending_reference
    c._search_session_id = candidate["session_id"]
    workers = []

    class FailedStart(Thread):
        def start(self):
            super().start()
            workers.append(self)
            raise RuntimeError("startup failed")

    with pytest.raises(RuntimeError, match="startup failed"):
        stop_and_restore(c, thread_factory=FailedStart)
    worker, = workers
    worker.join(3)
    assert not worker.is_alive() and not events
    assert c._alignment_pending_reference is candidate
    assert stop_and_restore(c, thread_factory=Thread) == 0
    c._search_thread.join(3)
    assert not c._search_thread.is_alive()
    assert events.count("restore_started") == 1
    assert c._search_status == "cancelled and restored"


def test_delayed_failed_worker_cannot_restore_after_new_search(completed_search):
    c, events = completed_search
    delayed = {}

    def factory(**kwargs):
        delayed.update(kwargs)

        def fail():
            raise RuntimeError("startup failed")

        return SimpleNamespace(start=fail)

    with pytest.raises(RuntimeError, match="startup failed"):
        stop_and_restore(c, thread_factory=factory)
    assert cancel_keep_current(c, thread_factory=Thread) == 0
    c._alignment_reference_history = []
    c._normalise_search_config = dict
    c._validate_shape_alignment_layout = lambda config: None
    new_worker = SimpleNamespace(start=lambda: None, is_alive=lambda: True)
    assert start_search(c, thread_factory=lambda **kwargs: new_worker) == 0
    session, progress = c._search_session_id, c._search_progress
    c._search_pause.set()
    delayed["target"](*delayed["args"])
    assert c._search_thread is new_worker and c._search_session_id == session
    assert c._search_progress is progress and c._search_status == "running"
    assert c._search_pause.is_set() and c.cgc
    assert events == ["completed_alignment_kept_without_reference", "search_start_requested"]
