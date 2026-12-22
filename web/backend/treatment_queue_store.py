"""Per-session treatment queues, job execution, and output reservations."""

import logging
import os
import re
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from threading import BoundedSemaphore, Lock, Thread, current_thread
from time import monotonic
from typing import Dict, List, Optional
from uuid import uuid4

from treatment_network_path import is_smb_path, normalize_smb_path, normalize_treatment_path
from treatment_state_repository import QueueHistoryEntry
from treatment_queue_scheduling import (
    DEFAULT_TREATMENT_MAX_WORKERS as DEFAULT_TREATMENT_MAX_WORKERS,
    _treatment_thread_context, _treatment_worker_count, next_batch, run_batch,
)


_TERMINAL = {"completed", "failed", "interrupted"}


class TreatmentQueueStore:
    """Session queues with independent manifest batches and durable snapshots.

    Queue jobs deliberately own an immutable recipe snapshot and a unique
    TreatmentDataService runtime id.  This prevents later interactive edits
    from changing a queued calculation or sharing its calculated OD result.
    """

    def __init__(self, repository=None, *, recover_publication=None, restored_root=None):
        self._lock = Lock()
        self._repository = repository
        self._queues: Dict[str, List[Dict[str, object]]] = {}
        self._workers: Dict[str, Thread] = {}
        self._output_reservations: Dict[str, str] = {}
        self._discarded_terminal_jobs: Dict[str, int] = {}
        self._last_progress_persist_at: Dict[str, float] = {}
        self._history_limit = 100
        self._sample_slots = BoundedSemaphore(_treatment_worker_count(100))
        if repository:
            for session_id, (jobs, discarded) in repository.load_queues().items():
                self._discarded_terminal_jobs[session_id] = discarded
                changed = False
                for job in jobs:
                    receipt = job.get("_publication")
                    deferred = receipt.get("unavailable_root") if isinstance(receipt, dict) else None
                    retry = (job.get("status") == "interrupted" and deferred and deferred == restored_root
                             and recover_publication is not None)
                    if job.get("status") == "running" or retry:
                        self._restore_running(job, recover_publication)
                        changed = True
                    elif job.get("status") == "queued":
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
                self._queues[session_id] = [
                    QueueHistoryEntry(job) if job.get("status") in _TERMINAL else job for job in jobs
                ]
                if changed:
                    self._persist_locked(session_id)

    @staticmethod
    def _restore_running(job, recover_publication):
        job.update(status="interrupted", phase="interrupted", completed_at=datetime.now(timezone.utc).isoformat(),
                   message="Server restarted during processing; this job was not retried.",
                   error="Server restarted before the job completed.")
        if "_publication" not in job or recover_publication is None:
            return
        try:
            outcome = recover_publication(job)
        except Exception as exc:
            job.update(message="Could not confirm DAT publication. Inspect the output before retrying.", error=str(exc))
        else:
            job.update(outcome, status="completed", phase="complete", error=None,
                       message="Verified the saved DAT and recovered its manifest after restart.")
            job.pop("_publication")

    @property
    def durable(self):
        return self._repository is not None

    def checkpoint_publication(self, job_id, receipt):
        """Keep the live job object stable while committing the pre-rename receipt."""
        with self._lock:
            for session_id, jobs in self._queues.items():
                for job in jobs:
                    if job["job_id"] == job_id and job["status"] == "running":
                        shadow = dict(job, _publication=deepcopy(receipt))
                        self._repository.save_queue(
                            session_id, [shadow if item is job else item for item in jobs],
                            self._discarded_terminal_jobs.get(session_id, 0),
                        )
                        job["_publication"] = shadow["_publication"]
                        return
        raise RuntimeError("DAT publication requires an active queue job")

    def _persist_locked(self, session_id):
        if self._repository:
            self._repository.save_queue(
                session_id,
                self._queues.get(session_id, []),
                self._discarded_terminal_jobs.get(session_id, 0),
            )

    @staticmethod
    def _public_job(job: Dict[str, object]) -> Dict[str, object]:
        return deepcopy({key: value for key, value in job.items() if key != "_publication"})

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
            reservations = [
                (self._output_reservation_key(path), f"queue:{job['job_id']}")
                for job in new_jobs if (path := self._output_path(job))
            ]
            keys = [key for key, _ in reservations]
            if len(keys) != len(set(keys)) or any(key in self._output_reservations for key in keys):
                raise ValueError("Output path is already reserved by an active queue or save operation")
            self._commit_edit_locked(session_id, self._queues.get(session_id, []) + new_jobs)
            self._output_reservations.update(reservations)
            return [self._public_job(job) for job in new_jobs]

    def snapshot(self, session_id: str) -> Dict[str, object]:
        with self._lock:
            jobs = self._queues.get(session_id, [])
            active_job = next((job for job in jobs if job["status"] == "running"), None)
            return {
                "running": session_id in self._workers,
                "persistence": "sqlite" if self._repository else "process_local",
                "restart_behavior": (
                    "Verified local DATs can finish on restart. Other running jobs are interrupted and queued jobs await Run."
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
                self._commit_edit_locked(session_id, jobs[:index] + jobs[index + 1:])
                self._release_output_locked(self._output_path(job), f"queue:{job_id}")
                return self._public_job(job)
        raise KeyError(job_id)

    @staticmethod
    def _output_path(job):
        return str((job["recipe"].get("output") or {}).get("path") or "")

    def _commit_edit_locked(self, session_id, jobs):
        """Publish membership, history and reservations only after the queue is durable."""
        terminal = [job for job in jobs if job["status"] in _TERMINAL]
        excess = max(0, len(terminal) - self._history_limit)
        if excess:
            stale_ids = {job["job_id"] for job in terminal[:excess]}
            jobs = [job for job in jobs if job["job_id"] not in stale_ids]
        discarded = self._discarded_terminal_jobs.get(session_id, 0) + excess
        if self._repository:
            self._repository.save_queue(session_id, jobs, discarded)
        self._queues[session_id] = jobs
        self._discarded_terminal_jobs[session_id] = discarded

    def _replace_job_locked(self, session_id, current, replacement):
        self._commit_edit_locked(session_id, [
            replacement if item is current else item for item in self._queues[session_id]
        ])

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
            except Exception:
                self._workers.pop(session_id, None)
                raise
            return True

    def update_job(self, job_id: str, **updates) -> None:
        with self._lock:
            for session_id, jobs in self._queues.items():
                for index, job in enumerate(jobs):
                    if job["job_id"] == job_id:
                        # Old history entries may already have a serialized snapshot.
                        if isinstance(job, QueueHistoryEntry):
                            job = jobs[index] = dict(job)
                        job.update(deepcopy(updates))
                        now = monotonic()
                        critical = bool({"status", "error", "saved", "result", "completed_at"} & updates.keys())
                        if critical or now - self._last_progress_persist_at.get(session_id, 0.0) >= 1.0:
                            self._persist_locked(session_id)
                            self._last_progress_persist_at[session_id] = now
                        return

    def _drain(self, session_id: str, executor) -> None:
        try:
            self._drain_jobs(session_id, executor)
        except Exception:
            logging.getLogger(__name__).exception("Treatment queue worker stopped")
        finally:
            # The normal empty-queue path unregisters while still under the lock.
            # A new worker may already be draining this session by now.
            with self._lock:
                if self._workers.get(session_id) is current_thread():
                    self._workers.pop(session_id)

    def _drain_jobs(self, session_id, executor):
        while True:
            with self._lock:
                batch = next_batch(self._queues.get(session_id, []))
                if not batch:
                    self._workers.pop(session_id, None)
                    return
            run_batch(batch, lambda job, parallel: self._run_job(session_id, job, executor, parallel))

    def _run_job(self, session_id, job, executor, parallel):
        with self._sample_slots if parallel else nullcontext():
            self._execute_job(session_id, job, executor, parallel)

    def _execute_job(self, session_id, job, executor, parallel):
        with self._lock:
            # A user can remove a selected job while it waits for a sample slot.
            if job["status"] != "queued" or not any(item is job for item in self._queues[session_id]):
                return
            recipe = deepcopy(job["recipe"])
            job_id = str(job["job_id"])
            active = dict(job, status="running", phase="preparing", error=None,
                          message="Preparing immutable treatment recipe.",
                          started_at=datetime.now(timezone.utc).isoformat())
            self._replace_job_locked(session_id, job, active)

        try:
            _treatment_thread_context.parallel_sample = parallel
            try:
                outcome = executor(job_id, recipe)
            finally:
                _treatment_thread_context.parallel_sample = False

            if not isinstance(outcome, dict):
                raise TypeError("Treatment executor must return a dictionary")
            changes = {
                "status": "completed", "phase": "complete",
                "message": str(outcome.get("message") or "Optical-density result saved."),
                **{key: deepcopy(outcome.get(key)) for key in ("result", "saved", "preparation")},
            }
        except Exception as exc:  # Job failures must remain observable.
            changes = {
                "status": "failed", "phase": "error",
                "message": "Processing failed; inspect error.", "error": str(exc),
            }

        with self._lock:
            finished = dict(active, **changes, completed_at=datetime.now(timezone.utc).isoformat())
            finished.pop("_publication", None)
            try:
                self._replace_job_locked(session_id, active, QueueHistoryEntry(finished) if self.durable else finished)
            except Exception as exc:
                # The executor already ran. Retain the output evidence and never
                # return this job to the pending list for automatic execution.
                active.update(finished, status="interrupted", phase="interrupted", error=str(exc),
                              message="Queue update failed. Inspect the output before retrying.")
                try:
                    self._persist_locked(session_id)
                except Exception:
                    logging.getLogger(__name__).exception("Could not persist interrupted treatment")
                raise
            finally:
                self._release_output_locked(self._output_path(active), f"queue:{job_id}")
