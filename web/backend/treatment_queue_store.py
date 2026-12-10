"""Per-session treatment queues, job execution, and output reservations."""

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from threading import BoundedSemaphore, Lock, Thread, current_thread, local
from time import monotonic
from typing import Dict, List, Optional
from uuid import uuid4

from treatment_network_path import is_smb_path, normalize_smb_path, normalize_treatment_path


DEFAULT_TREATMENT_MAX_WORKERS = 6
_treatment_thread_context = local()
logger = logging.getLogger(__name__)


def _treatment_worker_count(task_count: int) -> int:
    """Bound treatment work by task count, configured limit, and available CPUs."""
    try:
        configured = int(
            os.environ.get(
                "PYCONLYSE_TREATMENT_MAX_WORKERS",
                str(DEFAULT_TREATMENT_MAX_WORKERS),
            )
        )
    except ValueError:
        configured = DEFAULT_TREATMENT_MAX_WORKERS
    available_cpus = max(1, int(getattr(os, 'process_cpu_count', os.cpu_count)() or 1))
    return max(
        1,
        min(
            max(1, int(task_count or 1)),
            max(1, configured),
            available_cpus,
        ),
    )


class TreatmentQueueStore:
    """Session queues with independent manifest batches and durable snapshots.

    Queue jobs deliberately own an immutable recipe snapshot and a unique
    TreatmentDataService runtime id.  This prevents later interactive edits
    from changing a queued calculation or sharing its calculated OD result.
    """

    def __init__(self, repository=None):
        self._lock = Lock()
        self._repository = repository
        self._queues: Dict[str, List[Dict[str, object]]] = {}
        self._workers: Dict[str, Thread] = {}
        self._worker_errors: Dict[str, str] = {}
        self._output_reservations: Dict[str, str] = {}
        self._discarded_terminal_jobs: Dict[str, int] = {}
        self._last_progress_persist_at: Dict[str, float] = {}
        self._history_limit = 100
        self._sample_slots = BoundedSemaphore(_treatment_worker_count(100))
        if repository:
            for session_id, (jobs, discarded) in repository.load_queues().items():
                self._queues[session_id] = jobs
                self._discarded_terminal_jobs[session_id] = discarded
                changed = False
                for job in jobs:
                    if job.get("status") == "running":
                        uncertain = job.get("phase") == "saving" or job.get("saved") is not None
                        job.update({
                            "status": "interrupted",
                            "phase": "interrupted",
                            "message": "Server restarted during processing; this job was not retried.",
                            "error": "Server restarted before the job completed.",
                            "completed_at": datetime.now(timezone.utc).isoformat(),
                            "completion_unverified": uncertain,
                        })
                        changed = True
                    if job.get("status") == "queued" or job.get("completion_unverified"):
                        output_path = str((job.get("recipe", {}).get("output") or {}).get("path") or "")
                        try:
                            self._reserve_output_locked(output_path, f"queue:{job['job_id']}")
                        except ValueError:
                            job.update({
                                "status": "interrupted",
                                "phase": "interrupted",
                                "message": "Queued output conflicts with another restored job.",
                                "error": "Output reservation conflict after restart.",
                            })
                            changed = True
                if changed:
                    self._persist_locked(session_id)

    def _persist_locked(self, session_id):
        if self._repository:
            self._repository.save_queue(
                session_id,
                self._queues.get(session_id, []),
                self._discarded_terminal_jobs.get(session_id, 0),
            )

    def _commit_jobs_locked(self, session_id, jobs, *, prune=False):
        discarded = self._discarded_terminal_jobs.get(session_id, 0)
        if prune:
            eligible = [job for job in jobs if job["status"] in {"completed", "failed", "interrupted"}
                        and not job.get("completion_unverified")]
            excess = max(0, len(eligible) - self._history_limit)
            obsolete = {job["job_id"] for job in eligible[:excess]}
            jobs = [job for job in jobs if job["job_id"] not in obsolete]
            discarded += excess
        if self._repository:
            self._repository.save_queue(session_id, jobs, discarded)
        self._queues[session_id] = jobs
        self._discarded_terminal_jobs[session_id] = discarded

    @staticmethod
    def _output_path(job):
        return str((job["recipe"].get("output") or {}).get("path") or "")

    def _replace_job_locked(self, session_id, job_id, changes, *, prune=False):
        jobs = [{**job, **changes} if job["job_id"] == job_id else job
                for job in self._queues[session_id]]
        self._commit_jobs_locked(session_id, jobs, prune=prune)

    @staticmethod
    def _public_job(job: Dict[str, object]) -> Dict[str, object]:
        return deepcopy(job)

    @staticmethod
    def _output_reservation_key(output_path: str) -> str:
        """Normalize aliases conservatively so queue jobs cannot overwrite each other."""
        raw_path = str(output_path or "").strip()
        if is_smb_path(raw_path):
            return f"smb:{normalize_smb_path(raw_path).rstrip('/').casefold()}"
        if re.match(r"^[A-Za-z]:[\\/]", raw_path):
            normalized_windows_path = raw_path.replace("\\", "/").rstrip("/")
            return f"windows:{normalized_windows_path.casefold()}"
        normalized = os.path.realpath(normalize_treatment_path(raw_path)).rstrip(os.sep)
        return f"local:{normalized.casefold()}"

    def _reserve_output_locked(self, output_path: str, owner: str) -> None:
        if not output_path:
            return
        key = self._output_reservation_key(output_path)
        existing_owner = self._output_reservations.get(key)
        if existing_owner and existing_owner != owner:
            raise ValueError("Output path is already reserved by an active queue or save operation")
        self._output_reservations[key] = owner

    def _release_output_locked(self, output_path: str, owner: str) -> None:
        if not output_path:
            return
        key = self._output_reservation_key(output_path)
        if self._output_reservations.get(key) == owner:
            self._output_reservations.pop(key, None)

    def reserve_immediate_output(self, output_path: str) -> Optional[str]:
        if not output_path:
            return None
        owner = f"immediate:{uuid4().hex}"
        with self._lock:
            self._reserve_output_locked(output_path, owner)
        return owner

    def release_immediate_output(self, output_path: str, owner: Optional[str]) -> None:
        if not owner:
            return
        with self._lock:
            self._release_output_locked(output_path, owner)

    def enqueue(self, session_id: str, recipe: Dict[str, object]) -> Dict[str, object]:
        return self.enqueue_batch(session_id, [recipe])[0]

    def enqueue_batch(self, session_id, recipes):
        now = datetime.now(timezone.utc).isoformat()
        new_jobs = [{
            "job_id": uuid4().hex,
            "status": "queued",
            "phase": "queued",
            "message": "Queued; processing has not started.",
            "queued_at": now,
            "started_at": None,
            "completed_at": None,
            "error": None,
            "result": None,
            "saved": None,
            "recipe": deepcopy(recipe),
        } for recipe in recipes]
        with self._lock:
            reservations = [(self._output_reservation_key(output), f"queue:{job['job_id']}")
                            for job in new_jobs if (output := self._output_path(job))]
            keys = [key for key, _ in reservations]
            if len(keys) != len(set(keys)) or any(key in self._output_reservations for key in keys):
                raise ValueError("Output path is already reserved by an active queue or save operation")
            self._commit_jobs_locked(session_id, self._queues.get(session_id, []) + new_jobs, prune=True)
            self._output_reservations.update(reservations)
            return [self._public_job(job) for job in new_jobs]

    def snapshot(self, session_id: str) -> Dict[str, object]:
        with self._lock:
            jobs = self._queues.get(session_id, [])
            active_job = next((job for job in jobs if job["status"] == "running"), None)
            return {
                "running": session_id in self._workers,
                "worker_error": self._worker_errors.get(session_id),
                "persistence": "sqlite" if self._repository else "process_local",
                "restart_behavior": (
                    "Jobs survive restart; running jobs become interrupted and queued jobs await Run."
                    if self._repository else
                    "Queued jobs are lost when the backend process restarts."
                ),
                "active_job_id": active_job["job_id"] if active_job else None,
                "active_job_ids": [job["job_id"] for job in jobs if job["status"] == "running"],
                "max_parallel_samples": _treatment_worker_count(100),
                "pending_count": sum(job["status"] == "queued" for job in jobs),
                "discarded_terminal_jobs": self._discarded_terminal_jobs.get(session_id, 0),
                "history_limit": self._history_limit,
                "jobs": [self._public_job(job) for job in jobs],
            }

    def remove_queued(self, session_id: str, job_id: str) -> Dict[str, object]:
        with self._lock:
            jobs = self._queues.get(session_id, [])
            for index, job in enumerate(jobs):
                if job["job_id"] != job_id:
                    continue
                if job["status"] != "queued":
                    raise RuntimeError("Only queued jobs can be removed")
                self._commit_jobs_locked(session_id, jobs[:index] + jobs[index + 1:])
                self._release_output_locked(self._output_path(job), f"queue:{job_id}")
                return self._public_job(job)
        raise KeyError(job_id)

    def start(self, session_id: str, executor) -> bool:
        """Start one drain worker. Returns False when it is already draining."""
        with self._lock:
            if session_id in self._workers:
                return False
            worker = Thread(
                target=self._drain,
                args=(session_id, executor),
                daemon=True,
                name=f"treatment-queue-{session_id[:8]}",
            )
            self._workers[session_id] = worker
            try:
                worker.start()
            except BaseException:
                self._workers.pop(session_id, None)
                raise
            self._worker_errors.pop(session_id, None)
            return True

    def update_job(self, job_id: str, **updates) -> None:
        with self._lock:
            for session_id, jobs in self._queues.items():
                for job in jobs:
                    if job["job_id"] == job_id:
                        now = monotonic()
                        changes = deepcopy(updates)
                        critical = (bool({"status", "error", "saved", "result", "completed_at"} & updates.keys())
                                    or updates.get("phase") == "saving")
                        if critical or now - self._last_progress_persist_at.get(session_id, 0.0) >= 1.0:
                            self._replace_job_locked(session_id, job_id, changes)
                            self._last_progress_persist_at[session_id] = now
                        else:
                            job.update(changes)
                        return

    def _drain(self, session_id: str, executor) -> None:
        try:
            self._drain_jobs(session_id, executor)
        except BaseException as error:
            logger.exception("Treatment queue worker stopped")
            with self._lock:
                self._worker_errors[session_id] = str(error)
                jobs = self._queues.get(session_id, [])
                if any(job["status"] == "running" for job in jobs):
                    completed_at = datetime.now(timezone.utc).isoformat()
                    self._queues[session_id] = [
                        {**job, "status": "interrupted", "phase": "interrupted", "completed_at": completed_at,
                         "error": str(error), "completion_unverified": True,
                         "message": "Worker exited during processing. Inspect the output before retrying."}
                        if job["status"] == "running" else job for job in jobs
                    ]
                    try:
                        self._persist_locked(session_id)
                    except Exception:
                        logger.exception("Could not persist interrupted treatment jobs")
        finally:
            with self._lock:
                if self._workers.get(session_id) is current_thread():
                    self._workers.pop(session_id)

    def _drain_jobs(self, session_id, executor):
        while True:
            with self._lock:
                jobs = self._queues.get(session_id, [])
                pending = [item for item in jobs if item["status"] == "queued"]
                if not pending:
                    self._workers.pop(session_id, None)
                    return
                # Only manifest recipes have fully captured, independent noise
                # identities. Folder-set jobs inherit prior state and remain ordered.
                batch = []
                for item in pending:
                    if not (item["recipe"].get("provenance") or {}).get("vd2_project"):
                        break
                    batch.append(item)
                if not batch:
                    batch = pending[:1]
            if len(batch) > 1:
                with ThreadPoolExecutor(max_workers=_treatment_worker_count(len(batch)),
                                        thread_name_prefix="treatment-sample") as pool:
                    list(pool.map(lambda item: self._run_job(session_id, item, executor, True), batch))
            else:
                self._run_job(session_id, batch[0], executor, False)

    def _run_job(self, session_id, job, executor, parallel):
        with self._sample_slots if parallel else nullcontext():
            self._execute_job(session_id, job, executor, parallel)

    def _execute_job(self, session_id, job, executor, parallel):
        job_id = str(job["job_id"])
        with self._lock:
            current = next((item for item in self._queues.get(session_id, [])
                            if item["job_id"] == job_id and item["status"] == "queued"), None)
            if current is None:
                return
            recipe = deepcopy(current["recipe"])
            self._replace_job_locked(session_id, job_id, dict(
                status="running", phase="preparing", message="Preparing immutable treatment recipe.",
                started_at=datetime.now(timezone.utc).isoformat(), error=None,
            ))

        try:
            _treatment_thread_context.parallel_sample = parallel
            try:
                outcome = executor(job_id, recipe)
            finally:
                _treatment_thread_context.parallel_sample = False
            if not isinstance(outcome, dict):
                raise TypeError("Treatment executor must return a dictionary")
            changes = dict(status="completed", phase="complete",
                           message=str(outcome.get("message") or "Optical-density result saved."),
                           **{key: deepcopy(outcome.get(key)) for key in ("result", "saved", "preparation")})
        except Exception as exc:  # Job failures must remain observable.
            changes = dict(status="failed", phase="error", message="Processing failed; inspect error.", error=str(exc))

        with self._lock:
            current = next(item for item in self._queues[session_id] if item["job_id"] == job_id)
            changes["completed_at"] = datetime.now(timezone.utc).isoformat()
            uncertain = changes["status"] == "failed" and (current["phase"] == "saving" or current.get("saved") is not None)
            if uncertain:
                changes.update(status="interrupted", phase="interrupted", completion_unverified=True,
                               message="Inspect the output before retrying. Save completion is unverified.")
            try:
                self._replace_job_locked(session_id, job_id, changes, prune=True)
            except Exception:
                # The executor ran. Preserve its evidence, including any saved
                # path, and retain the output reservation across a failed commit.
                current.update(changes, status="interrupted", phase="interrupted", completion_unverified=True,
                               message="Queue result commit failed. Inspect the output before retrying.")
                try:
                    self._persist_locked(session_id)
                except Exception:
                    logger.exception("Could not persist interrupted treatment job")
                raise
            if not uncertain:
                self._release_output_locked(self._output_path(current), f"queue:{job_id}")
