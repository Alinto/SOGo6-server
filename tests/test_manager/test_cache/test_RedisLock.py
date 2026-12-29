"""Unit tests for the Redis locks (context manager and decorator), on an in-memory fake of the lock commands."""
import threading
import time
from unittest.mock import MagicMock

import pytest
from redis import exceptions as rexc

from app.manager.cache import RedisLock
from app.manager.cache.RedisLock import held_locks, lock_keys, redis_lock, with_redis_lock
from app.utils import errors as err
from app.utils.exceptions import RequestException
from tests._redis_fakes import FakeLockCache


@pytest.fixture
def cache(monkeypatch):
    """The fake is also the default client (app.service.sogo_cache) of the locks."""
    fake = FakeLockCache()
    monkeypatch.setattr("app.service.sogo_cache", lambda: fake)
    return fake


# ---------- keys ----------

@pytest.mark.parametrize("keys, expected", [
    (None, []),
    ("", []),
    ("a", ["a"]),
    (["b", "a", "b", ""], ["a", "b"]),
    ((key for key in ["x"]), ["x"]),
])
def test_lock_keys(keys, expected):
    assert lock_keys(keys) == expected


def test_no_key_no_lock_no_redis(monkeypatch):
    monkeypatch.setattr("app.service.sogo_cache", MagicMock(side_effect=AssertionError("redis used")))
    with redis_lock([]) as held:
        assert held is None


# ---------- redis_lock ----------

def test_lock_held_in_block_and_released_after(cache):
    with redis_lock("k") as held:
        assert held is not None and held.keys == ["k"]
        assert cache.exists_each(["k"]) == [True]
    assert cache.locks == {}
    assert cache.closed == 1   # the default client goes back to the pool


def test_lock_released_on_exception(cache):
    with pytest.raises(ValueError):
        with redis_lock("k"):
            raise ValueError("boom")
    assert cache.locks == {}


def test_busy_lock_raises_the_given_error(cache):
    cache.hold("k")
    with pytest.raises(RequestException) as raised:
        with redis_lock("k", wait=0, error=err.ERROR_TMP_DRAFT_LOCKED):
            pytest.fail("entered a busy lock")
    assert raised.value.error == err.ERROR_TMP_DRAFT_LOCKED
    assert cache.locks["k"][0] == "someone-else"   # left to its holder


def test_busy_lock_default_error(cache):
    cache.hold("k")
    with pytest.raises(RequestException) as raised:
        with redis_lock("k", wait=0):
            pass
    assert raised.value.error == err.ERROR_CACHE_LOCK_BUSY


def test_waits_for_the_holder_to_release(cache):
    cache.hold("k", token="other")
    threading.Timer(0.1, cache.lock_release, args=(["k"], "other")).start()
    with redis_lock("k", wait=2) as held:
        assert cache.locks["k"][0] == held.token


def test_expired_lock_is_taken(cache):
    cache.hold("k", ttl=0.05)
    time.sleep(0.1)
    with redis_lock("k", wait=0):
        pass


def test_all_keys_or_none(cache):
    cache.hold("b")
    with pytest.raises(RequestException):
        with redis_lock(["a", "b", "c"], wait=0):
            pass
    assert set(cache.locks) == {"b"}   # "a" and "c" not taken


def test_release_leaves_a_lock_taken_by_someone_else(cache):
    """The TTL ran out during the block and another request took the lock: it must stay its own."""
    with redis_lock("k", ttl=0.05):
        time.sleep(0.1)
        cache.hold("k", token="next")
    assert cache.locks["k"][0] == "next"


def test_refresh(cache):
    with redis_lock("k", ttl=0.2) as held:
        time.sleep(0.15)
        assert held.refresh() is True
        time.sleep(0.15)
        assert cache.exists_each(["k"]) == [True]
        cache.locks["k"] = ("stolen", time.monotonic() + 60)
        assert held.refresh() is False


def test_given_client_is_not_closed(cache):
    other = FakeLockCache()
    with redis_lock("k", cache=other):
        assert "k" in other.locks and not cache.locks
    assert other.closed == 0


def test_redis_down(monkeypatch):
    down = MagicMock()
    down.lock_acquire.side_effect = rexc.ConnectionError("down")
    with pytest.raises(RequestException) as raised:
        with redis_lock("k", cache=down):
            pass
    assert raised.value.error == err.ERROR_CACHE_NOT_REACHABLE


def test_release_when_redis_is_down_does_not_fail():
    flaky = MagicMock()
    flaky.lock_acquire.return_value = True
    flaky.lock_release.side_effect = rexc.ConnectionError("down")
    with redis_lock("k", cache=flaky):
        pass


def test_held_longer_than_ttl_is_logged(cache, caplog):
    with redis_lock("k", ttl=0.01):
        time.sleep(0.05)
    assert "longer than their TTL" in caplog.text


# ---------- with_redis_lock ----------

class Booker:
    """A check then a write on a shared store: the race the locks are for."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.booked: list[str] = []
        self.locked_keys: list[list[str]] = []

    @with_redis_lock(keys=lambda args: [f"res:{r}" for r in args["resources"] or []], wait=0.01,
                     error=err.ERROR_CALENDAR_RESOURCE_LOCKED)
    def book(self, who, resources=None, force=False):
        free = len(self.booked) < self.capacity   # check...
        time.sleep(0.05)                          # ...the other request runs here...
        if not free:
            raise RuntimeError("full")
        self.booked.append(who)                   # ...then write
        return who


def test_decorator_keys_from_arguments_by_name(cache):
    seen = []
    @with_redis_lock(keys=lambda args: seen.append(dict(args)) or "k")
    def func(a, b=2, *, c=3):
        return a + b + c
    assert func(1, c=4) == 7
    assert seen == [{"a": 1, "b": 2, "c": 4}]
    assert cache.acquire_calls == 1 and cache.locks == {}


def test_decorator_without_keys_does_not_lock(monkeypatch):
    monkeypatch.setattr("app.service.sogo_cache", MagicMock(side_effect=AssertionError("redis used")))
    assert Booker(1).book("alice") == "alice"
    assert Booker(1).book("alice", resources=[]) == "alice"


def test_decorator_keeps_the_function_metadata():
    assert Booker.book.__name__ == "book"


def test_decorator_busy_raises_its_error(cache):
    cache.hold("res:room")
    with pytest.raises(RequestException) as raised:
        Booker(1).book("alice", resources=["room"])
    assert raised.value.error == err.ERROR_CALENDAR_RESOURCE_LOCKED


def _last_slot_booking(booked):
    """Book a resource with one slot: a check, then a write after a while (the other request runs meanwhile)."""
    def book(who, resource):
        free = len(booked) < 1
        time.sleep(0.05)
        if not free:
            return "full"
        booked.append(who)
        return who
    return book


def _run_at_once(book):
    results: list = []
    threads = [threading.Thread(target=lambda who=who: results.append(book(who, "room"))) for who in ("alice", "bob")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_two_concurrent_bookings_of_the_last_slot(cache, monkeypatch):
    """Two requests at once for the last slot: exactly one gets it, the other waits, then sees it full."""
    monkeypatch.setattr(RedisLock, "LOCK_POLL_INTERVAL", 0.01)
    booked: list = []
    book = with_redis_lock(keys=lambda args: f"res:{args['resource']}", wait=1)(_last_slot_booking(booked))
    results = _run_at_once(book)
    assert len(booked) == 1
    assert sorted(results) == sorted([booked[0], "full"])


def test_without_lock_both_get_the_last_slot():
    """The same race without the lock: both see the slot free and take it (what the lock prevents)."""
    booked: list = []
    _run_at_once(_last_slot_booking(booked))
    assert len(booked) == 2


# ---------- held_locks ----------

def test_held_locks(cache):
    cache.hold("a")
    assert held_locks(["a", "b"]) == [True, False]
    assert held_locks([]) == []
