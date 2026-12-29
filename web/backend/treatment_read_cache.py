"""Bounded read sharing for session-scoped H5 snapshots."""

from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass
from threading import Lock


@dataclass
class _Entry:
    key: tuple
    result: Future
    cost: int = 0


def stable_source(source, *extra_datasets):
    # A revision of the container cannot track an independently changing dataset.
    for name in (
        "raw_data",
        "deleted/data",
        "timedelays",
        "wavelengths",
        *extra_datasets,
    ):
        if name not in source:
            continue
        data = source[name]
        if (
            data.file.id != source.id
            or getattr(data, "is_virtual", False)
            or getattr(data, "external", None)
        ):
            return False
    if "metadata" in source:
        if source["metadata"].file.id != source.id:
            return False
        status = source["metadata"].attrs.get("status", "")
        if isinstance(status, bytes):
            status = status.decode("ascii", "replace")
        if str(status).lower() not in ("", "completed", "complete", "stopped"):
            return False
    return True


class SessionReadCache:
    """One current file per session, bounded across the service. No open files."""

    def __init__(self, max_bytes=32 * 1024 * 1024, max_entries=4):
        self._lock = Lock()
        self._entries = OrderedDict()
        self._max_bytes = max_bytes
        self._max_entries = max_entries

    def clear(self, session=None):
        with self._lock:
            if session is None:
                self._entries.clear()
            else:
                self._entries.pop(session, None)

    def get(self, session, key, load):
        """Load returns a snapshot and its byte cost, or zero to skip retention."""
        with self._lock:
            entry = self._entries.get(session)
            owner = entry is None or entry.key != key
            if owner:
                entry = _Entry(key, Future())
                self._entries[session] = entry
            self._entries.move_to_end(session)
            if len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

        # Neither the reader nor a waiting tab holds a cache or service lock.
        if not owner:
            return entry.result.result()
        try:
            values, cost = load()
        except BaseException as exc:
            with self._lock:
                if self._entries.get(session) is entry:
                    del self._entries[session]
            entry.result.set_exception(exc)
            raise

        with self._lock:
            if self._entries.get(session) is entry:
                if not cost or cost > self._max_bytes:
                    del self._entries[session]
                else:
                    entry.cost = cost
                    self._entries.move_to_end(session)
                    while sum(e.cost for e in self._entries.values()) > self._max_bytes:
                        self._entries.popitem(last=False)
        entry.result.set_result(values)
        return values
