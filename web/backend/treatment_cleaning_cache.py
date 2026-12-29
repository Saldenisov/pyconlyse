"""Short-lived H5 cleaning profiles, isolated by session and source revision."""

from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass
from threading import Lock

import numpy as np
from treatment_cleaning_h5 import read_h5_traces
from treatment_h5_conversion import _file_revision, h5py


@dataclass
class _Entry:
    key: tuple
    result: Future
    cost: int = 0


def _stable_source(source):
    # A revision of the container cannot track an independently changing dataset.
    for name in ("raw_data", "deleted/data", "timedelays", "wavelengths"):
        if name not in source:
            continue
        data = source[name]
        if data.file.id != source.id or data.is_virtual or data.external:
            return False
    if "metadata" in source:
        status = source["metadata"].attrs.get("status", "")
        if isinstance(status, bytes):
            status = status.decode("ascii", "replace")
        if str(status).lower() not in ("", "completed", "complete", "stopped"):
            return False
    return True


def _key(path, info):
    return (
        path.absolute(),
        _file_revision(path),
        info.number_maps,
        np.asarray(info.wavelengths).tobytes(),
        np.asarray(info.timedelays).tobytes(),
    )


class CleaningProfileCache:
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

    def read(self, session, path, opener, info):
        key = _key(path, info)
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
            with h5py.File(path, "r") as source:
                reusable = _stable_source(source)
                values = read_h5_traces(
                    path, opener, info, for_sam=True, handle=source, revision=key[1]
                )
            if _file_revision(path) != key[1]:
                raise ValueError(
                    "H5 source changed while reading the cleaning profiles"
                )
            traces, deleted, profiles = values
            # Include a conservative per-row allowance for the descriptor,
            # array view, fingerprint, list entry and Python scalar objects.
            cost = (
                traces.nbytes + 512 * len(profiles) + len(key[-1]) + len(key[-2]) + 1024
            )
            traces.setflags(write=False)
            for profile in profiles:
                profile.trace.setflags(write=False)
            values = traces, deleted, tuple(profiles)
        except BaseException as exc:
            with self._lock:
                if self._entries.get(session) is entry:
                    del self._entries[session]
            entry.result.set_exception(exc)
            raise

        with self._lock:
            if self._entries.get(session) is entry:
                if not reusable or cost > self._max_bytes:
                    del self._entries[session]
                else:
                    entry.cost = cost
                    self._entries.move_to_end(session)
                    while sum(e.cost for e in self._entries.values()) > self._max_bytes:
                        self._entries.popitem(last=False)
        entry.result.set_result(values)
        return values
