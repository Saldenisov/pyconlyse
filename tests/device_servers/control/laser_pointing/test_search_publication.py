"""Exercise the handoff from an active search to a completed alignment."""

from threading import Event, Thread
from types import SimpleNamespace

import pytest

from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing
from DeviceServers.control.laser_pointing.search_lifecycle import (
    _finish_search,
    cancel_keep_current,
    stop_and_restore,
)


@pytest.mark.parametrize("request_stop", [stop_and_restore, cancel_keep_current])
@pytest.mark.parametrize("converged", [True, False])
def test_pending_reference_belongs_to_worker_until_it_exits(request_stop, converged):
    published, resume = Event(), Event()
    c = object.__new__(DS_LaserPointing)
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
