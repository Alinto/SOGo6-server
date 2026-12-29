"""
Locks shared by every worker and server of SOGo, held in Redis.

A lock is a Redis key whose value is the token of its holder, with a TTL: if the holder dies, the lock
expires by itself and the next request gets in. Only the holder (same token) releases or extends it.

* ``redis_lock(keys, ...)``: context manager holding the locks of the keys for the duration of the block;
* ``with_redis_lock(keys=..., ...)``: decorator doing the same around a function, the keys built from its arguments.

Several keys are taken together or not at all (one Lua script), so two requests locking an overlapping set of
keys in any order never block each other forever. No key, no lock: nothing is sent to Redis.

The TTL must be longer than the work done under the lock: past it, the lock expires and another request can get
in while the first one is still working (a warning is logged when it happens). For long work, extend it with
``HeldLock.refresh``.
"""
from __future__ import annotations

import functools
import inspect
import time
from collections.abc import Callable, Iterable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, ParamSpec, TypeVar
from uuid import uuid4

from redis import exceptions as rexc

from app.manager.cache.ClientRedis import ClientRedis
from app.utils import errors as err
from app.utils.errors import E
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_cache

P = ParamSpec("P")
R = TypeVar("R")

DEFAULT_LOCK_TTL: float = 30.0   # seconds a lock lives if its holder never releases it
DEFAULT_LOCK_WAIT: float = 5.0   # seconds to wait for a lock held by another request
LOCK_POLL_INTERVAL: float = 0.05 # seconds between two attempts while waiting

LockKeys = str | Iterable[str] | None


def lock_keys(keys: LockKeys) -> list[str]:
    """Normalize keys: one key or several, without duplicates or empty ones, sorted (stable logs and tests)."""
    if keys is None:
        return []
    if isinstance(keys, str):
        return [keys] if keys else []
    return sorted({key for key in keys if key})


def _cache_or_default(cache: ClientRedis | None) -> tuple[ClientRedis, bool]:
    """Return the client to use and whether it was opened here (then it must be closed)."""
    if cache is not None:
        return cache, False
    from app.service import sogo_cache  # pylint: disable=import-outside-toplevel  # app.service imports the manager layer
    return sogo_cache(), True


@dataclass
class HeldLock:
    """Locks taken by ``redis_lock``, given to the block."""
    keys: list[str]
    token: str
    ttl: float
    cache: ClientRedis
    acquired_at: float = field(default_factory=time.monotonic)

    def refresh(self, ttl: float | None = None) -> bool:
        """Extend the locks to ttl (default: the TTL they were taken with) from now.

        :return: False if some lock was lost (expired, then taken by another request)
        """
        ttl = ttl or self.ttl
        extended: int = self.cache.lock_refresh(self.keys, self.token, int(ttl * 1000))
        self.ttl, self.acquired_at = ttl, time.monotonic()
        return extended == len(self.keys)


def acquire(keys: list[str], *, ttl: float, wait: float, cache: ClientRedis) -> str | None:
    """Take the locks of keys, waiting at most wait seconds for a holder to release them.

    :return: The token of the locks, None if they are still held by someone else after wait
    :raises RequestException: ERROR_CACHE_NOT_REACHABLE if Redis cannot be reached
    """
    token: str = str(uuid4())
    deadline: float = time.monotonic() + wait
    try:
        while not cache.lock_acquire(keys, token, int(ttl * 1000)):
            if time.monotonic() >= deadline:
                return None
            time.sleep(LOCK_POLL_INTERVAL)
    except (rexc.ConnectionError, rexc.TimeoutError) as e:
        logger_cache.error("Cannot reach redis to lock %s: %s", keys, repr(e))
        raise RequestException(f"Cannot lock {keys}", error=err.ERROR_CACHE_NOT_REACHABLE) from e
    return token


def release(keys: list[str], token: str, cache: ClientRedis) -> None:
    """Release the locks taken with token. If Redis cannot be reached, they expire by themselves."""
    try:
        cache.lock_release(keys, token)
    except (rexc.ConnectionError, rexc.TimeoutError) as e:
        logger_cache.warning("Cannot release the locks %s, they will expire: %s", keys, repr(e))


@contextmanager
def redis_lock(keys: LockKeys, *, ttl: float = DEFAULT_LOCK_TTL, wait: float = DEFAULT_LOCK_WAIT,
               error: E = err.ERROR_CACHE_LOCK_BUSY, cache: ClientRedis | None = None) -> Generator[HeldLock | None]:
    """Hold the locks of keys for the duration of the block, released when it ends (exception or not).

    :param keys: One key, several keys or none (then no lock: the block runs and gets None)
    :param ttl: Seconds the locks live if they are never released (holder dead)
    :param wait: Seconds to wait for locks held by another request; 0 to fail at once
    :param error: Error of the RequestException raised when the locks are still held after wait
    :param cache: Redis client, default: one from the worker pool, closed at the end
    :raises RequestException: error if the locks are busy, ERROR_CACHE_NOT_REACHABLE if Redis is down
    """
    keys_list: list[str] = lock_keys(keys)
    if not keys_list:
        yield None
        return
    client, opened = _cache_or_default(cache)
    try:
        token: str | None = acquire(keys_list, ttl=ttl, wait=wait, cache=client)
        if token is None:
            logger_cache.info("Locks %s still held after %ss", keys_list, wait)
            raise RequestException(error.m, error=error)
        held = HeldLock(keys_list, token, ttl, client)
        try:
            yield held
        finally:
            held_for: float = time.monotonic() - held.acquired_at
            if held_for > held.ttl:
                logger_cache.warning("Locks %s held %.1fs, longer than their TTL %ss: another request may have got in",
                                     keys_list, held_for, held.ttl)
            release(keys_list, token, client)
    finally:
        if opened:
            client.close()


def with_redis_lock(keys: Callable[[dict[str, Any]], LockKeys], *, ttl: float = DEFAULT_LOCK_TTL,
                    wait: float = DEFAULT_LOCK_WAIT,
                    error: E = err.ERROR_CACHE_LOCK_BUSY) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorator: run the function under ``redis_lock``, the keys built from its arguments.

    ``keys`` gets the arguments of the call by name (defaults included, ``self`` too for a method) and returns
    one key, several or none (then the function runs without lock and without any call to Redis)::

        @with_redis_lock(keys=lambda args: [f"resource_lock:{r.uid}" for r in args["resources"] or []],
                         error=err.ERROR_CALENDAR_RESOURCE_LOCKED)
        def create_event(self, ..., resources: list[CalResource] | None = None) -> CalEvent:

    A function must not call another one locking the same keys: it would wait for itself, then fail.
    """
    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        signature: inspect.Signature = inspect.signature(func)

        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            bound: inspect.BoundArguments = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            keys_list: list[str] = lock_keys(keys(bound.arguments))
            if not keys_list:
                return func(*args, **kwargs)
            with redis_lock(keys_list, ttl=ttl, wait=wait, error=error):
                return func(*args, **kwargs)
        return wrapper
    return decorator


def held_locks(keys: list[str], cache: ClientRedis | None = None) -> list[bool]:
    """Tell for each lock key if it is held right now (one round trip). Only a hint: it may change just after."""
    if not keys:
        return []
    client, opened = _cache_or_default(cache)
    try:
        return client.exists_each(keys)
    finally:
        if opened:
            client.close()
