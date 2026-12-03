"""Deterministic, hardware-free concurrency checks for fit request coalescing."""

from concurrent.futures import Future, ThreadPoolExecutor
from functools import lru_cache
from threading import Barrier, Event

import pytest

from DeviceServers.control.laser_pointing import fit_cache


@pytest.fixture
def follower_waiting(monkeypatch):
    waiting = Event()
    class ObservedFuture(Future):
        def result(self, *args, **kwargs):
            waiting.set()
            return super().result(*args, **kwargs)
    monkeypatch.setattr(fit_cache, 'Future', ObservedFuture)
    return waiting


def test_simultaneous_identical_keys_compute_once_and_share_the_result(follower_waiting):
    started, release = Event(), Event()
    calls, result = [], object()
    @lru_cache(maxsize=4)
    def fit(pixels, shape, threshold):
        calls.append((pixels, shape, threshold))
        started.set()
        assert release.wait(5.)
        return result
    args = (b'pixels', (32, 32), 20.)
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(fit_cache.singleflight_cached, fit, *args)
        try:
            assert started.wait(5.)
            second = workers.submit(fit_cache.singleflight_cached, fit, *args)
            assert follower_waiting.wait(5.)
        finally:
            release.set()
        assert first.result(timeout=5.) is result
        assert second.result(timeout=5.) is result
    assert calls == [args]


@pytest.mark.parametrize('same_function', [True, False])
def test_unrelated_keys_compute_concurrently(same_function):
    rendezvous = Barrier(2)
    def first(value):
        rendezvous.wait(timeout=5.)
        return ('first', value)
    def second(value):
        rendezvous.wait(timeout=5.)
        return ('second', value)
    other_function, other_arg = (first, 'b') if same_function else (second, 'a')
    with ThreadPoolExecutor(max_workers=2) as workers:
        left = workers.submit(fit_cache.singleflight_cached, first, 'a')
        right = workers.submit(fit_cache.singleflight_cached, other_function, other_arg)
        assert left.result(timeout=5.) == ('first', 'a')
        assert right.result(timeout=5.) == ('first' if same_function else 'second', other_arg)


class FitInterrupted(BaseException):
    pass


@pytest.mark.parametrize('error_type', [ValueError, FitInterrupted])
def test_exceptions_reach_followers_and_completed_failures_can_retry(follower_waiting, error_type):
    started, release = Event(), Event()
    calls, fail = [], [True]
    result = object()
    def fit(value):
        calls.append(value)
        started.set()
        assert release.wait(5.)
        if fail[0]:
            raise error_type('fit failed')
        return result
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(fit_cache.singleflight_cached, fit, 'pixels')
        try:
            assert started.wait(5.)
            second = workers.submit(fit_cache.singleflight_cached, fit, 'pixels')
            assert follower_waiting.wait(5.)
        finally:
            release.set()
        for pending in (first, second):
            with pytest.raises(error_type, match='fit failed'):
                pending.result(timeout=5.)
        assert first.exception() is second.exception()
    assert calls == ['pixels']
    fail[0] = False
    assert fit_cache.singleflight_cached(fit, 'pixels') is result
    assert calls == ['pixels', 'pixels']


def test_warm_underlying_cache_reuses_its_result():
    calls = []
    @lru_cache(maxsize=4)
    def fit(value):
        calls.append(value)
        return object()
    first = fit_cache.singleflight_cached(fit, 'pixels')
    assert fit_cache.singleflight_cached(fit, 'pixels') is first
    assert calls == ['pixels']
    assert fit.cache_info().hits == 1 and fit.cache_info().misses == 1


def test_helper_does_not_retain_completed_results_in_place_of_the_underlying_cache():
    def uncached(value):
        return object()
    first = fit_cache.singleflight_cached(uncached, 'pixels')
    assert fit_cache.singleflight_cached(uncached, 'pixels') is not first
