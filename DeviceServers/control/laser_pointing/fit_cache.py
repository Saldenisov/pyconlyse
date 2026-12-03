"""Coalesce identical in-flight fits without retaining their results."""

from concurrent.futures import Future
from threading import Lock


_pending = {}
_pending_guard = Lock()


def singleflight_cached(function, *hashable_args):
    """Call a cached function once for concurrent identical argument tuples.

    The callable and every argument belong to the key. Different keys compute
    outside the registry guard. Only the underlying cache retains completed
    results; this helper shares in-flight results and exceptions, then forgets
    them. Callers must preserve the cached function's result-mutation contract.
    A function must not recursively request its own in-flight key.
    """
    key = (function, hashable_args)
    with _pending_guard:
        future = _pending.get(key)
        leader = future is None
        if leader:
            future = Future()
            _pending[key] = future
    if not leader:
        return future.result()
    try:
        result = function(*hashable_args)
    except BaseException as error:
        # Wake followers even if the computing thread is interrupted.
        future.set_exception(error)
        raise
    else:
        future.set_result(result)
        return result
    finally:
        with _pending_guard:
            if _pending.get(key) is future:
                del _pending[key]
