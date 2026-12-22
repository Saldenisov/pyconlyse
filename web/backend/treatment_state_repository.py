"""Durable, per-browser treatment session and queue snapshots."""

import json
import os
import sqlite3
import sys
import weakref
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from threading import Lock


class QueueHistoryEntry(dict):
    """Store-owned terminal record. The queue replaces it on any edit.

    Cache only the JSON fragment, never expose it as a persisted job field.
    Loading an inactive session does not populate this cache.
    """
    encoded = None


def _claim_service_owner(database):
    """Hold one OS lock for the service lifetime. A crash releases it automatically."""
    owner = database.with_name(database.name + ".owner.lock").open("a+b")
    try:
        # Never delete the file. Other owners must lock the same inode.
        owner.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(owner.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        owner.close()
        raise RuntimeError(f"Cannot claim exclusive treatment queue ownership for {database}: {exc}") from exc
    return owner


class TreatmentStateRepository:
    # Bound extra memory across all browsers, including histories with large previews.
    _history_cache_limit = 16 * 1024 * 1024
    _history_cache_entries = 256

    def __init__(self, path, *, service_owner=False):
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            raise ValueError("Treatment state database path must be absolute")
        self.path = candidate.resolve()
        self._lock = Lock()
        self._cached_history = deque()
        self._cached_bytes = 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._owner = _claim_service_owner(self.path) if service_owner else None
        try:
            self._initialize()
        except BaseException:
            if self._owner:
                self._owner.close()
            raise

    def _initialize(self):
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS treatment_session (
                    session_id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS treatment_queue (
                    session_id TEXT PRIMARY KEY,
                    jobs_json TEXT NOT NULL,
                    discarded_terminal_jobs INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS treatment_setting (
                    name TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(str(self.path), timeout=10)
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _encode(value):
        def convert(item):
            if isinstance(item, Path):
                return str(item)
            if hasattr(item, "tolist"):
                return item.tolist()
            if hasattr(item, "item"):
                return item.item()
            raise TypeError(f"Unsupported treatment state value: {type(item).__name__}")

        return json.dumps(value, ensure_ascii=False, allow_nan=False, default=convert)

    def load_sessions(self):
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT session_id, state_json FROM treatment_session"
            ).fetchall()
        return {session_id: json.loads(payload) for session_id, payload in rows}

    def save_session(self, session_id, state):
        payload = self._encode(state)
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO treatment_session (session_id, state_json) VALUES (?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET state_json=excluded.state_json",
                (session_id, payload),
            )

    def delete_session(self, session_id=None):
        with self._lock, self._connect() as connection:
            if session_id is None:
                connection.execute("DELETE FROM treatment_session")
            else:
                connection.execute(
                    "DELETE FROM treatment_session WHERE session_id=?", (session_id,)
                )

    def load_queues(self):
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT session_id, jobs_json, discarded_terminal_jobs FROM treatment_queue"
            ).fetchall()
        return {
            session_id: (json.loads(payload), int(discarded))
            for session_id, payload, discarded in rows
        }

    def _encode_job(self, job):
        if not isinstance(job, QueueHistoryEntry):
            return self._encode(job)
        if job.encoded is not None:
            return job.encoded
        encoded = self._encode(job)
        size = sys.getsizeof(encoded)
        if size <= self._history_cache_limit:
            while (self._cached_bytes + size > self._history_cache_limit
                   or len(self._cached_history) >= self._history_cache_entries):
                reference, previous_size = self._cached_history.popleft()
                previous = reference()
                if previous is not None:
                    previous.encoded = None
                self._cached_bytes -= previous_size
            job.encoded = encoded
            self._cached_history.append((weakref.ref(job), size))
            self._cached_bytes += size
        return encoded

    def _encode_queue(self, jobs):
        # Capture every hit before inserting misses. Otherwise a single miss can
        # evict the next entry in turn and force the entire history to re-encode.
        fragments = []
        missing = []
        for job in jobs:
            cached = job.encoded if isinstance(job, QueueHistoryEntry) else None
            if cached is None:
                missing.append((len(fragments), job))
            fragments.append(cached)
        for index, job in missing:
            fragments[index] = self._encode_job(job)
        return "[" + ", ".join(fragments) + "]"

    def save_queue(self, session_id, jobs, discarded_terminal_jobs=0):
        # Keep the existing JSON array and FULL-synchronous single-row commit.
        with self._lock:
            payload = self._encode_queue(jobs)
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO treatment_queue (session_id, jobs_json, discarded_terminal_jobs) "
                    "VALUES (?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
                    "jobs_json=excluded.jobs_json, "
                    "discarded_terminal_jobs=excluded.discarded_terminal_jobs",
                    (session_id, payload, int(discarded_terminal_jobs)),
                )

    def get_setting(self, name):
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM treatment_setting WHERE name=?", (name,)
            ).fetchone()
        return row[0] if row else None

    def save_setting(self, name, value):
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO treatment_setting (name, value) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                (name, value),
            )
