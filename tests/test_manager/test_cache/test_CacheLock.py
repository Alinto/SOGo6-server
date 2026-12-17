"""Unit tests for CacheLock - the cache is a fake keeping its keys in memory."""

from threading import Timer

import pytest

from app.manager.cache.CacheLock import CacheLock
from app.utils import errors as err
from app.utils.exceptions import RequestException


class FakeCache:
    def __init__(self):
        self.keys = {}
        self.ttls = {}

    def set(self, key, value, ttl, nx=False):
        if nx and key in self.keys:
            return False
        self.keys[key] = value
        self.ttls[key] = ttl
        return True

    def get(self, key, expected_type):
        return self.keys.get(key)

    def delete(self, *keys):
        for key in keys:
            self.keys.pop(key, None)
        return len(keys)


# ========== Tests for the lock ==========


def test_held_then_released():
    cache = FakeCache()
    with CacheLock(cache, "k"):
        assert "k" in cache.keys and cache.ttls["k"] > 0
    assert not cache.keys


def test_taken_again_by_its_thread():
    """A write holding the lock calls another one taking it: it does not wait for itself, and releases it once."""
    cache = FakeCache()
    with CacheLock(cache, "k"):
        with CacheLock(cache, "k"):
            pass
        assert "k" in cache.keys
    assert not cache.keys


def test_held_by_another_refused_after_waiting():
    cache = FakeCache()
    cache.keys["k"] = "another"
    with pytest.raises(RequestException) as exc_info:
        with CacheLock(cache, "k", wait=0.1):
            pass
    assert exc_info.value.error is err.ERROR_CACHE_LOCK_TIMEOUT
    assert cache.keys["k"] == "another"


def test_taken_once_released_by_another():
    cache = FakeCache()
    cache.keys["k"] = "another"
    Timer(0.1, cache.delete, args=("k",)).start()
    with CacheLock(cache, "k", wait=5):
        assert cache.keys["k"] != "another"
    assert not cache.keys


def test_expired_lock_taken_by_another_not_released():
    """A lock past its time to live, taken by another request, stays to it."""
    cache = FakeCache()
    with CacheLock(cache, "k"):
        cache.keys["k"] = "another"
    assert cache.keys["k"] == "another"


def test_without_cache_nothing_locked():
    with CacheLock(None, "k"):
        pass


# ========== Tests for the actions run once released ==========


def test_action_run_once_released():
    """A slow action, as sending mails, never keeps the other requests waiting for the lock."""
    cache = FakeCache()
    done = []
    with CacheLock(cache, "k"):
        with CacheLock(cache, "k"):
            CacheLock.after_release(lambda: done.append(set(cache.keys)))
        assert not done
    assert done == [set()]


def test_action_run_at_once_without_lock():
    done = []
    CacheLock.after_release(lambda: done.append(True))
    assert done == [True]


def test_action_run_when_the_write_fails():
    """The write was done before its action was asked: its mails go all the same."""
    done = []
    with pytest.raises(ValueError):
        with CacheLock(FakeCache(), "k"):
            CacheLock.after_release(lambda: done.append(True))
            raise ValueError
    assert done == [True]


def test_action_run_when_the_release_fails():
    """The mails of the write go even if the cache fails to release the lock, never during a later request."""
    cache = FakeCache()
    done = []

    def failing_get(key, expected_type):
        raise ConnectionError

    with pytest.raises(ConnectionError):
        with CacheLock(cache, "k"):
            CacheLock.after_release(lambda: done.append(True))
            cache.get = failing_get
    assert done == [True]
    CacheLock.after_release(lambda: done.append(False))
    assert done == [True, False]
