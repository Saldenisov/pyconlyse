"""Serialize VD2 manifest transactions across cooperating local writers."""

from contextlib import contextmanager
import errno
import os
from pathlib import Path
from threading import Lock, RLock
import time
from weakref import WeakValueDictionary


# The manifest itself is atomically replaced. Keep the lock on a stable sibling.
# Never unlink it on release: a waiter may already have the old file open.
LOCK_NAME = ".vd2-manifest.lock"
WRITER_TIMEOUT = 5.0
_registry = WeakValueDictionary()
_registry_lock = Lock()


class _Gate:
    def __init__(self):
        self.mutex = RLock()
        self.held = False


def _try_lock(handle):
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _claim(handle, deadline):
    while True:
        try:
            _try_lock(handle)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"VD2 project writer busy: {handle.name}") from exc
            time.sleep(min(remaining, 0.01))


@contextmanager
def project_writer(manifest):
    """Lock before loading mutable state. Closing the handle also releases a crashed writer."""
    root = Path(manifest).parent.resolve()
    with _registry_lock:
        gate = _registry.get(root)
        if gate is None:
            gate = _registry[root] = _Gate()
    deadline = time.monotonic() + WRITER_TIMEOUT
    if not gate.mutex.acquire(timeout=WRITER_TIMEOUT):
        raise TimeoutError(f"VD2 project writer busy: {root}")
    try:
        # A transaction can call the atomic publisher on the same thread.
        if gate.held:
            yield
            return
        path = root / LOCK_NAME
        if path.is_symlink():
            raise ValueError("Linked VD2 project lock")
        with path.open("a+b") as owner:
            _claim(owner, deadline)
            gate.held = True
            try:
                yield
            finally:
                gate.held = False
    finally:
        gate.mutex.release()
