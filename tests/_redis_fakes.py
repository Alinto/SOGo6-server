"""In-memory stand-in for the lock commands of ClientRedis, safe across threads (one Redis instance shared by the workers)."""
import threading
import time


class FakeLockCache:
    """Atomic like the Lua scripts of ClientRedis: lock_acquire takes all the keys or none, release/refresh check the token."""

    def __init__(self):
        self._guard = threading.Lock()
        self.locks: dict[str, tuple[str, float]] = {}   # key -> (token, expires at, monotonic)
        self.acquire_calls = 0
        self.closed = 0

    def _alive(self, key):
        entry = self.locks.get(key)
        if entry and entry[1] <= time.monotonic():
            del self.locks[key]
            return None
        return entry

    def lock_acquire(self, keys, token, ttl_ms):
        with self._guard:
            self.acquire_calls += 1
            if any(self._alive(key) for key in keys):
                return False
            for key in keys:
                self.locks[key] = (token, time.monotonic() + ttl_ms / 1000)
            return True

    def lock_release(self, keys, token):
        with self._guard:
            mine = [key for key in keys if (self._alive(key) or ("",))[0] == token]
            for key in mine:
                del self.locks[key]
            return len(mine)

    def lock_refresh(self, keys, token, ttl_ms):
        with self._guard:
            mine = [key for key in keys if (self._alive(key) or ("",))[0] == token]
            for key in mine:
                self.locks[key] = (token, time.monotonic() + ttl_ms / 1000)
            return len(mine)

    def exists_each(self, keys):
        with self._guard:
            return [self._alive(key) is not None for key in keys]

    def hold(self, key, token="someone-else", ttl=60.0):
        """Take a lock as another request would."""
        with self._guard:
            self.locks[key] = (token, time.monotonic() + ttl)

    def close(self):
        self.closed += 1
