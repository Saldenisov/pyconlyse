"""Deterministic contracts for the software-only treatment queue runner."""

import sys
import time
from pathlib import Path
from threading import Event, Lock

import pytest

BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_api import TreatmentQueueStore
from treatment_state_repository import TreatmentStateRepository
import treatment_queue_store


def _wait_for(event, timeout=2.0):
    """Wait on a controllable event without polling queue timing."""
    assert event.wait(timeout), "queue worker did not reach expected state"


def _wait_until(predicate, timeout=2.0):
    """Wait for a state transition using the queue's observable snapshot."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    assert predicate(), "queue did not reach expected state"


def _named_recipe(name):
    return {
        "name": name,
        "output": {"path": f"/tmp/{name}.dat"},
    }


def test_enqueue_freezes_recipe_before_later_session_edits():
    queue = TreatmentQueueStore()
    recipe = {
        "paths": {"ABS": "/data/abs-a.h5"},
        "config": {
            "convert_to_h5": True,
            "cleaning": {"enabled": True, "angle_threshold": 1.5},
        },
    }

    job = queue.enqueue("session-immutable", recipe)

    # Simulate later edits in the live session and in caller-owned payloads.
    recipe["paths"]["ABS"] = "/data/abs-b.h5"
    recipe["config"]["cleaning"]["angle_threshold"] = 99.0

    stored = queue.snapshot("session-immutable")["jobs"][0]
    assert stored["job_id"] == job["job_id"]
    assert stored["recipe"] == {
        "paths": {"ABS": "/data/abs-a.h5"},
        "config": {
            "convert_to_h5": True,
            "cleaning": {"enabled": True, "angle_threshold": 1.5},
        },
    }


def test_enqueue_has_no_processing_side_effects():
    queue = TreatmentQueueStore()
    calls = []

    def executor(job_id, recipe):
        calls.append((job_id, recipe))
        return {"result": {"ok": True}}

    queued = queue.enqueue("session-side-effects", {"paths": {"ABS": "a.h5"}})

    assert calls == []
    snapshot = queue.snapshot("session-side-effects")
    assert snapshot["running"] is False
    assert snapshot["pending_count"] == 1
    assert snapshot["jobs"][0]["status"] == "queued"
    assert snapshot["jobs"][0]["job_id"] == queued["job_id"]


def test_queue_reserves_duplicate_output_path_while_pending():
    queue = TreatmentQueueStore()
    queue.enqueue("session-reservation", _named_recipe("first"))

    with pytest.raises(ValueError, match="already reserved"):
        queue.enqueue("session-reservation", _named_recipe("first"))


def test_output_reservation_is_global_and_released_after_queued_removal():
    queue = TreatmentQueueStore()
    first = queue.enqueue(
        "session-a",
        {"output": {"path": "C:/Runs/Result.dat"}},
    )

    with pytest.raises(ValueError, match="already reserved"):
        queue.enqueue(
            "session-b",
            {"output": {"path": r"c:\runs\result.dat"}},
        )

    removed = queue.remove_queued("session-a", first["job_id"])
    assert removed["job_id"] == first["job_id"]
    released = queue.enqueue(
        "session-b",
        {"output": {"path": r"c:\runs\result.dat"}},
    )
    assert released["recipe"]["output"]["path"] == r"c:\runs\result.dat"


def test_queued_and_running_jobs_block_immediate_output_reservation():
    queue = TreatmentQueueStore()
    output_path = "C:/Runs/active.dat"
    job = queue.enqueue("session-queued", {"output": {"path": output_path}})

    with pytest.raises(ValueError, match="already reserved"):
        queue.reserve_immediate_output(output_path)

    entered = Event()
    release = Event()
    finished = Event()

    def executor(_job_id, _recipe):
        entered.set()
        _wait_for(release)
        finished.set()
        return {}

    assert queue.start("session-queued", executor) is True
    _wait_for(entered)
    with pytest.raises(ValueError, match="already reserved"):
        queue.reserve_immediate_output(output_path)
    release.set()
    _wait_for(finished)
    _wait_until(lambda: not queue.snapshot("session-queued")["running"])
    assert job["job_id"]


def test_immediate_save_reservation_blocks_queue_until_released():
    queue = TreatmentQueueStore()
    output_path = "C:/Runs/immediate.dat"
    owner = queue.reserve_immediate_output(output_path)

    with pytest.raises(ValueError, match="already reserved"):
        queue.enqueue("session-queue", {"output": {"path": output_path}})

    queue.release_immediate_output(output_path, owner)
    job = queue.enqueue("session-queue", {"output": {"path": output_path}})
    assert job["status"] == "queued"


@pytest.mark.parametrize("should_fail", [False, True])
def test_terminal_queue_job_releases_output_reservation(should_fail):
    queue = TreatmentQueueStore()
    output_path = "C:/Runs/terminal.dat"
    queue.enqueue("session-terminal", {"output": {"path": output_path}})

    def executor(_job_id, _recipe):
        if should_fail:
            raise RuntimeError("simulated terminal failure")
        return {"result": {"ok": True}}

    assert queue.start("session-terminal", executor) is True
    _wait_until(lambda: not queue.snapshot("session-terminal")["running"])
    owner = queue.reserve_immediate_output(output_path)
    assert owner
    queue.release_immediate_output(output_path, owner)


def test_remove_only_removes_queued_job_and_sessions_are_isolated():
    queue = TreatmentQueueStore()
    first = queue.enqueue("session-a", _named_recipe("a"))
    second = queue.enqueue("session-b", _named_recipe("b"))

    removed = queue.remove_queued("session-a", first["job_id"])
    assert removed["job_id"] == first["job_id"]
    assert queue.snapshot("session-a")["jobs"] == []
    assert queue.snapshot("session-b")["jobs"][0]["job_id"] == second["job_id"]

    entered = Event()
    release = Event()

    def executor(_job_id, _recipe):
        entered.set()
        _wait_for(release)

    active = queue.enqueue("session-a", _named_recipe("active"))
    assert queue.start("session-a", executor) is True
    _wait_for(entered)
    with pytest.raises(RuntimeError, match="Only queued jobs"):
        queue.remove_queued("session-a", active["job_id"])
    release.set()


def test_start_executes_jobs_sequentially_in_enqueue_order():
    queue = TreatmentQueueStore()
    entered_first = Event()
    release_first = Event()
    calls = []
    calls_lock = Lock()

    def executor(job_id, recipe):
        with calls_lock:
            calls.append((job_id, recipe["name"], "entered"))
        if recipe["name"] == "first":
            entered_first.set()
            _wait_for(release_first)
        with calls_lock:
            calls.append((job_id, recipe["name"], "finished"))
        return {"result": {"name": recipe["name"]}}

    first = queue.enqueue("session-sequential", _named_recipe("first"))
    second = queue.enqueue("session-sequential", _named_recipe("second"))
    assert queue.start("session-sequential", executor) is True
    _wait_for(entered_first)

    assert [entry[1] for entry in calls] == ["first"]
    assert queue.snapshot("session-sequential")["jobs"][1]["status"] == "queued"

    release_first.set()
    _wait_until(
        lambda: all(
            item["status"] == "completed"
            for item in queue.snapshot("session-sequential")["jobs"]
        )
    )
    assert [entry[1] for entry in calls if entry[2] == "entered"] == [
        "first",
        "second",
    ]
    sequential_ids = [
        item["job_id"] for item in queue.snapshot("session-sequential")["jobs"]
    ]
    assert sequential_ids == [
        first["job_id"],
        second["job_id"],
    ]


def test_enqueue_while_running_is_drained_after_active_job():
    queue = TreatmentQueueStore()
    entered = Event()
    release = Event()
    entered_names = []

    def executor(_job_id, recipe):
        entered_names.append(recipe["name"])
        if recipe["name"] == "active":
            entered.set()
            _wait_for(release)
        return {"result": recipe["name"]}

    queue.enqueue("session-append", _named_recipe("active"))
    assert queue.start("session-append", executor) is True
    _wait_for(entered)

    appended = queue.enqueue("session-append", _named_recipe("appended"))
    snapshot = queue.snapshot("session-append")
    assert snapshot["active_job_id"]
    assert snapshot["pending_count"] == 1
    assert next(
        item for item in snapshot["jobs"] if item["job_id"] == appended["job_id"]
    )["status"] == "queued"

    release.set()
    _wait_until(
        lambda: not queue.snapshot("session-append")["running"]
        and all(
            item["status"] == "completed"
            for item in queue.snapshot("session-append")["jobs"]
        )
    )
    assert entered_names == ["active", "appended"]


def test_failed_job_remains_visible_with_error_and_does_not_abort_later_jobs():
    queue = TreatmentQueueStore()
    entered = []

    def executor(_job_id, recipe):
        entered.append(recipe["name"])
        if recipe["name"] == "bad":
            raise RuntimeError("conversion failed")
        return {"result": {"name": recipe["name"]}}

    queue.enqueue("session-failure", _named_recipe("bad"))
    queue.enqueue("session-failure", _named_recipe("good"))
    assert queue.start("session-failure", executor) is True

    _wait_until(lambda: not queue.snapshot("session-failure")["running"])
    jobs = queue.snapshot("session-failure")["jobs"]
    assert entered == ["bad", "good"]
    assert jobs[0]["status"] == "failed"
    assert jobs[0]["error"] == "conversion failed"
    assert jobs[0]["completed_at"]
    assert jobs[1]["status"] == "completed"


def test_queue_executor_surface_is_software_only():
    queue = TreatmentQueueStore()
    hardware_calls = []

    def executor(_job_id, recipe):
        # A queue executor receives only the frozen recipe. Hardware clients
        # are intentionally absent from this software-only boundary.
        assert set(recipe) == {"software_only", "convert_to_h5", "cleaning", "output"}
        return {"result": {"hardware_calls": len(hardware_calls)}}

    queue.enqueue(
        "session-software-only",
        {
            "software_only": True,
            "convert_to_h5": True,
            "cleaning": {"enabled": True, "angle_threshold": 2.0},
            "output": {"path": "/tmp/software-only.dat"},
        },
    )
    assert queue.start("session-software-only", executor) is True
    _wait_until(lambda: not queue.snapshot("session-software-only")["running"])

    job = queue.snapshot("session-software-only")["jobs"][0]
    assert job["status"] == "completed"
    assert job["result"] == {"hardware_calls": 0}
    assert hardware_calls == []


def test_queue_edits_publish_only_after_saved(tmp_path, monkeypatch):
    repo = TreatmentStateRepository(tmp_path / "queue.sqlite3")
    queue = TreatmentQueueStore(repo)
    save_queue = repo.save_queue

    def reject_save(*_):
        raise OSError("disk unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(repo, "save_queue", reject_save)
        with pytest.raises(OSError, match="disk unavailable"):
            queue.enqueue_batch("s", [_named_recipe("one"), _named_recipe("two")])
        assert queue.snapshot("s")["jobs"] == []
        assert repo.load_queues() == {}

    job = queue.enqueue("s", _named_recipe("one"))
    monkeypatch.setattr(repo, "save_queue", reject_save)
    with pytest.raises(OSError, match="disk unavailable"):
        queue.remove_queued("s", job["job_id"])
    assert queue.snapshot("s")["jobs"] == [job]
    with pytest.raises(ValueError, match="already reserved"):
        queue.enqueue("t", _named_recipe("one"))

    monkeypatch.setattr(repo, "save_queue", save_queue)
    assert TreatmentQueueStore(repo).snapshot("s")["jobs"] == [job]
    queue.remove_queued("s", job["job_id"])
    assert queue.enqueue("t", _named_recipe("one"))["status"] == "queued"


def test_queue_launch_failure_releases_worker_registration(monkeypatch):
    queue = TreatmentQueueStore()
    queue.enqueue("s", _named_recipe("one"))

    def refuse_start(_):
        raise RuntimeError("thread unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(treatment_queue_store.Thread, "start", refuse_start)
        with pytest.raises(RuntimeError, match="thread unavailable"):
            queue.start("s", lambda *_: {})
        assert not queue.snapshot("s")["running"]
    assert queue.start("s", lambda *_: {})
    _wait_until(lambda: not queue.snapshot("s")["running"])
    assert queue.snapshot("s")["jobs"][0]["status"] == "completed"


def test_invalid_executor_result_is_visible_and_drain_continues():
    queue = TreatmentQueueStore()
    queue.enqueue("s", _named_recipe("bad"))
    queue.enqueue("s", _named_recipe("good"))
    assert queue.start("s", lambda _, recipe: {} if recipe["name"] == "good" else None)
    _wait_until(lambda: not queue.snapshot("s")["running"])
    failed, completed = queue.snapshot("s")["jobs"]
    assert failed["status"] == "failed"
    assert "must return a dictionary" in failed["error"]
    assert completed["status"] == "completed"


def test_removed_job_from_a_selected_batch_cannot_write_into_reused_output(monkeypatch):
    queue = TreatmentQueueStore()
    recipe = _named_recipe("reserved")
    old = queue.enqueue("first", recipe)
    calls = []
    run = queue._run_job

    def before_execution(session, job, executor, parallel):
        # The worker selected this job before removal, then waited for a slot.
        queue.remove_queued(session, old["job_id"])
        queue.enqueue("other", recipe)
        run(session, job, executor, parallel)

    monkeypatch.setattr(queue, "_run_job", before_execution)
    queue.start("first", lambda job_id, _: calls.append(job_id) or {})
    _wait_until(lambda: not queue.snapshot("first")["running"])
    assert calls == []
    assert queue.snapshot("other")["pending_count"] == 1
    with pytest.raises(ValueError, match="already reserved"):
        queue.enqueue("third", recipe)


@pytest.mark.parametrize("fail_at", ["running", "completed"])
def test_worker_commit_failure_never_duplicates_execution(tmp_path, monkeypatch, fail_at):
    repo = TreatmentStateRepository(tmp_path / "queue.sqlite3")
    queue = TreatmentQueueStore(repo)
    entry = queue.enqueue("s", _named_recipe("test"))
    calls = []
    save = repo.save_queue

    def commit(session, jobs, discarded):
        if jobs and jobs[0]["status"] == fail_at:
            raise OSError("database unavailable")
        save(session, jobs, discarded)

    def execute(job_id, _):
        calls.append(job_id)
        return {"saved": {"path": "test.dat"}}

    with monkeypatch.context() as patch:
        patch.setattr(repo, "save_queue", commit)
        assert queue.start("s", execute)
        _wait_until(lambda: not queue.snapshot("s")["running"])
    current = queue.snapshot("s")["jobs"][0]
    restored = TreatmentQueueStore(repo).snapshot("s")["jobs"][0]
    if fail_at == "running":
        assert current == restored == entry
        assert not calls
    else:
        assert current["status"] == restored["status"] == "interrupted"
        assert current["saved"] == restored["saved"] == {"path": "test.dat"}
        assert "database unavailable" in current["error"]
    assert queue.start("s", execute)
    _wait_until(lambda: not queue.snapshot("s")["running"])
    assert calls == [entry["job_id"]]


def test_ordered_folder_separates_parallel_manifest_batches(monkeypatch):
    from threading import Barrier, BoundedSemaphore, Lock
    import treatment_queue_scheduling as scheduling

    monkeypatch.setattr(scheduling, "_treatment_worker_count", lambda count: 2)
    queue = TreatmentQueueStore()
    queue._sample_slots = BoundedSemaphore(2)
    barrier = Barrier(2)
    events = []
    lock = Lock()
    for label in ("first", "second", "folder", "fourth", "fifth"):
        provenance = {} if label == "folder" else {"vd2_project": {"sample": label}}
        queue.enqueue("run", {"label": label, "provenance": provenance})

    def execute(_job_id, recipe):
        label = recipe["label"]
        if label != "folder":
            assert scheduling._treatment_thread_context.parallel_sample
            barrier.wait(timeout=5)
        else:
            assert not scheduling._treatment_thread_context.parallel_sample
        with lock:
            events.append(label)
        return {}

    queue._drain_jobs("run", execute)
    assert set(events[:2]) == {"first", "second"}
    assert events[2] == "folder"
    assert set(events[3:]) == {"fourth", "fifth"}
    assert all(item["status"] == "completed" for item in queue.snapshot("run")["jobs"])


def test_progress_checkpoint_only_encodes_active_jobs_and_preserves_history(tmp_path, monkeypatch):
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    history = [
        {"job_id": str(index), "recipe": {"label": "test"}, "status": "completed",
         "result": {"sample": [[index / 3.0] * 8 for _ in range(8)]}}
        for index in range(20)
    ]
    repo.save_queue("run", history, 3)
    queue = TreatmentQueueStore(repo)
    active = queue.enqueue("run", {"label": "active"})["job_id"]
    queue.update_job(active, status="running")
    encoded = []
    encode = repo._encode

    def track(job):
        encoded.append(job["job_id"])
        return encode(job)

    monkeypatch.setattr(repo, "_encode", track)
    monkeypatch.setattr(treatment_queue_store, "monotonic", lambda: 10**12)
    queue.update_job(active, progress={"current": 3})
    queue.checkpoint_publication(active, {"saved": {"bytes": 17}})
    queue.update_job(active, saved={"bytes": 17})
    assert encoded == [active] * 3

    rows, discarded = repo.load_queues()["run"]
    assert rows[:-1] == history and discarded == 3
    assert rows[-1]["progress"] == {"current": 3}
    assert rows[-1]["saved"] == rows[-1]["_publication"]["saved"] == {"bytes": 17}
    queue.update_job("0", result={"changed": True})
    assert repo.load_queues()["run"][0][0]["result"] == {"changed": True}
    assert "_publication" not in queue.snapshot("run")["jobs"][-1]


def test_checkpoint_encoding_failure_keeps_prior_durable_snapshot(tmp_path):
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    queue = TreatmentQueueStore(repo)
    job = queue.enqueue("run", {"label": "running"})
    queue.update_job(job["job_id"], status="running")
    before = repo.load_queues()
    with pytest.raises(ValueError):
        queue.checkpoint_publication(job["job_id"], {"result": float("nan")})
    assert repo.load_queues() == before
    queue.update_job(job["job_id"], saved={"bytes": 17})
    assert "_publication" not in repo.load_queues()["run"][0][0]


def test_history_cache_eviction_preserves_other_sessions_and_discard_counts(tmp_path):
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    repo._history_cache_limit = 1500
    queue = TreatmentQueueStore(repo)
    queue._history_limit = 2
    for session in ("one", "two", "one", "two"):
        queue.enqueue_batch(session, [{"label": str(i)} for i in range(3)])
        queue._drain_jobs(session, lambda _, recipe: {"result": {"sample": [recipe["label"]] * 48}})
        assert 0 < repo._cached_bytes <= repo._history_cache_limit
    restored = TreatmentQueueStore(TreatmentStateRepository(repo.path))
    restored._history_limit = queue._history_limit
    for session in ("one", "two"):
        snapshot = queue.snapshot(session)
        assert snapshot["discarded_terminal_jobs"] == 4
        assert snapshot == restored.snapshot(session)
        assert [job["result"]["sample"][0] for job in snapshot["jobs"]] == ["1", "2"]


def test_warm_batch_preserves_hits_when_history_exceeds_cache_by_one(tmp_path, monkeypatch):
    repo = TreatmentStateRepository(tmp_path / "jobs.db")
    history = [
        {"job_id": str(i), "status": "completed", "recipe": {"label": "вода"}}
        for i in range(4)
    ]
    repo._history_cache_limit = 3 * sys.getsizeof(repo._encode(history[0]))
    repo.save_queue("run", history)
    queue = TreatmentQueueStore(repo)
    active = queue.enqueue("run", {"label": "active"})["job_id"]
    queue.update_job(active, status="running")
    encode = repo._encode
    misses = []

    def track(job):
        if job["status"] == "completed":
            misses.append(job["job_id"])
        return encode(job)

    monkeypatch.setattr(repo, "_encode", track)
    for step in range(8):
        misses.clear()
        queue.update_job(active, saved={"bytes": step})
        assert len(misses) == 1
        assert repo._cached_bytes <= repo._history_cache_limit
        rows, _ = repo.load_queues()["run"]
        assert rows[:-1] == history
        assert rows[-1]["saved"] == {"bytes": step}
