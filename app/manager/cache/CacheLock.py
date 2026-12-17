from __future__ import annotations
from typing import TYPE_CHECKING, Callable

from threading import local
from time import monotonic, sleep

from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.maths.sogo_hash import generate_uuid

if TYPE_CHECKING:
    from types import TracebackType

    from app.manager.cache.ClientRedis import ClientRedis


class CacheLock:
    """Lock on a key of the cache, held by one request at a time across the processes of the server (the workers of
    the REST API and of the DAV server, the agent): the database has no transaction, a write reading an object then
    writing it holds the lock of that object, and another one waits for its release.

    The thread holding a lock takes it again without waiting, and releases it with its first holding only: a write
    calls another write of the same object. A lock lives _TTL seconds, released then even if its holder never does; it
    is released only by its holder, by the token it wrote. Without cache, nothing is locked. A slow action of a write,
    as sending its mails, runs once its thread holds no lock (see after_release).
    """

    _TTL: int = 60
    _WAIT: float = 10.0
    _POLL: float = 0.05
    # Keys of the locks held by the current thread, and the actions it runs once it holds none
    _held: local = local()

    def __init__(self, cache: ClientRedis | None, key: str, wait: float = _WAIT) -> None:
        """``wait`` is the number of seconds to wait for the lock held by another request."""
        self._cache: ClientRedis | None = cache
        self._key: str = key
        self._wait: float = wait
        self._token: str = generate_uuid()
        self._holding: bool = False

    def __enter__(self) -> CacheLock:
        """Take the lock, waiting for its release by another request.

        :raises RequestException: ERROR_CACHE_LOCK_TIMEOUT when another request still holds it after the wait
        """
        held: set[str] = CacheLock._held_keys()
        if self._cache is None or self._key in held:
            return self
        deadline: float = monotonic() + self._wait
        while not self._cache.set(key=self._key, value=self._token, ttl=CacheLock._TTL, nx=True):
            if monotonic() >= deadline:
                raise RequestException(error=err.ERROR_CACHE_LOCK_TIMEOUT)
            sleep(CacheLock._POLL)
        held.add(self._key)
        self._holding = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Release the lock taken by this holding, unless it expired and another request took it since."""
        if not self._holding or self._cache is None:
            return
        held: set[str] = CacheLock._held_keys()
        held.discard(self._key)
        self._holding = False
        try:
            if self._cache.get(self._key, expected_type=str) == self._token:
                self._cache.delete(self._key)
        finally:
            if not held:
                # Asked by the write before it failed, if it did: its mails go all the same, as when sent at once, and
                # never during a later request of the thread
                actions: list[Callable[[], None]] = CacheLock._actions()
                while actions:
                    actions.pop(0)()

    @staticmethod
    def after_release(action: Callable[[], None]) -> None:
        """Run an action once the current thread holds no lock, at once when it holds none: a slow action, as sending
        the mails of a write, never keeps the other requests waiting for a lock."""
        if CacheLock._held_keys():
            CacheLock._actions().append(action)
        else:
            action()

    @staticmethod
    def _held_keys() -> set[str]:
        """Return the keys of the locks the current thread holds."""
        if not hasattr(CacheLock._held, "keys"):
            CacheLock._held.keys = set()
        return CacheLock._held.keys

    @staticmethod
    def _actions() -> list[Callable[[], None]]:
        """Return the actions the current thread runs once it holds no lock."""
        if not hasattr(CacheLock._held, "actions"):
            CacheLock._held.actions = []
        return CacheLock._held.actions
