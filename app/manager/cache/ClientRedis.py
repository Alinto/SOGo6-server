from collections.abc import Generator
from json import dumps as json_dumps, loads as json_loads
from json.decoder import JSONDecodeError
from typing import cast, Type
import logging
from uuid import uuid4

from redis import Redis, exceptions as rexc, ConnectionPool
from redis.cache import CacheConfig
from yarl import URL

from app.utils.exceptions import AggravatedException, BugException
from app.utils import errors as err
from app.utils import constants as cs
from app.utils import redis_keys as rk
from app.utils.logger.logger import logger_cache

# Mapping from hash field name to the sorted set that indexes that field.
# When sort_by matches one of these keys, the corresponding sorted set is
# used directly (redis-side sort + pagination via ZRANGE).
SORT_FIELD_TO_ZSET: dict[str, str] = {
    cs.SESSION_LAST_SEEN: cs.ZSET_USER_SESSIONS_ACTIVITY,
    cs.USER_UID:          cs.ZSET_USER_SESSIONS_UID,
    cs.USER_DOMAIN:       cs.ZSET_USER_SESSIONS_DOMAIN,
}

#Values of these keys are never written in the logs (MFA secrets, pending enrollments, counters)
_MASKED_KEY_PREFIXES: tuple[str, ...] = (rk.MFA,)

#Decrement a counter only if it still exists: a DECR on an expired counter would create it without TTL
_LUA_DECR_IF_EXISTS = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    return redis.call('DECR', KEYS[1])
end
return 0
"""

#Increment a field of a hash only if the hash still exists: HINCRBY would create it without TTL
_LUA_HINCR_IF_EXISTS = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    return redis.call('HINCRBY', KEYS[1], ARGV[1], ARGV[2])
end
return false
"""

#Locks (see RedisLock): the value of a lock key is the token of its holder, so only the holder releases or
#extends it. All the keys are taken or none: two requests locking overlapping keys wait for each other, but never
#forever (a request waiting for a key holds none of the others, so no deadlock).
_LUA_LOCK_ACQUIRE = """
for _, key in ipairs(KEYS) do
    if redis.call('EXISTS', key) == 1 then
        return 0
    end
end
for _, key in ipairs(KEYS) do
    redis.call('SET', key, ARGV[1], 'PX', ARGV[2])
end
return 1
"""

_LUA_LOCK_RELEASE = """
local released = 0
for _, key in ipairs(KEYS) do
    if redis.call('GET', key) == ARGV[1] then
        released = released + redis.call('DEL', key)
    end
end
return released
"""

_LUA_LOCK_REFRESH = """
local refreshed = 0
for _, key in ipairs(KEYS) do
    if redis.call('GET', key) == ARGV[1] then
        refreshed = refreshed + redis.call('PEXPIRE', key, ARGV[2])
    end
end
return refreshed
"""


def _loggable(key: str, value: object) -> object:
    """
    Value to write in the logs for this key: masked for sensitive keys
    """
    if key.startswith(_MASKED_KEY_PREFIXES):
        return "***"
    return value


# redis_logger = logging.getLogger("redis")
# redis_logger.setLevel(logging.DEBUG)

class ClientRedis():
    """
    Client for redis, the cache system
    """
    #TODO fallback and timeout handling


    def __init__(self, url_str: str = "", resp3: bool = True, connection_pool: ConnectionPool | None = None):
        """
        Initialize the client.
        It's initiated with a url to avoid having a lof of parameters.
        That wats all parameters are in the query

        SOGo force the decode_responses=True.
        SOGo will use RESP3 (needs REDIS 6.0). A client built from its url has no client side cache of redis-py
        (CacheConfig): it is not thread-safe, it reads the invalidation messages on the connection of another
        thread, which then times out. The clients of sogo_cache() borrow their connection from the pool of their
        worker, with the client side cache only on demand (see build_pool).
        SOGo greatly encourages the use of username/password with that can only access one redis db
        Such db being only for this user/SOGo.

        SOGo use json to serialize data. The library pickle is not safe as it will execute code.

        With connection_pool, the client borrows its connection from this pool (see build_pool)
        instead of opening its own: close() gives the connection back to the pool.

        :param url_str: Url for redis, ignored if connection_pool is given
        :type url_str: str
        :param resp3: use RESP3, ignored if connection_pool is given
        :type resp3: bool
        :param connection_pool: shared pool built by build_pool
        :type connection_pool: ConnectionPool | None
        """
        super().__init__()

        if connection_pool is not None:
            self.redis = Redis(connection_pool=connection_pool)
            self.cache = connection_pool.cache is not None
            return

        redis_url = URL(url_str)
        redis_url = redis_url.update_query(decode_responses="Yes")
        self.cache = False
        if resp3:
            redis_url = redis_url.update_query(protocol=3)
        redis_connstring = str(redis_url)
        logger_cache.info("Setting Redis client for %s", redis_url.with_password(None).with_user(None))
        self.redis = Redis.from_url(redis_connstring)

    @staticmethod
    def build_pool(url_str: str, resp3: bool = True, client_cache: bool = True) -> ConnectionPool:
        """
        Build a connection pool, meant to be shared by all the clients of a worker process
        (one TCP connection + AUTH + HELLO per pooled connection instead of per client).
        The pool is thread safe and reconnects by itself after a fork.

        :param url_str: Url for redis
        :type url_str: str
        :param resp3: use RESP3
        :type resp3: bool
        :param client_cache: enable the client side cache (only with RESP3).
                             Keep it off for keys written by several workers and read right away
                             (counters, MFA): the invalidation is asynchronous.
        :type client_cache: bool
        :return: the pool
        :rtype: ConnectionPool
        """
        redis_url = URL(url_str).update_query(decode_responses="Yes")
        kwargs: dict = {}
        if resp3:
            redis_url = redis_url.update_query(protocol=3)
            if client_cache:
                kwargs["cache_config"] = CacheConfig()
        logger_cache.info("Setting Redis connection pool for %s (client cache: %s)",
                          redis_url.with_password(None).with_user(None), bool(kwargs))
        return ConnectionPool.from_url(str(redis_url), **kwargs)

    def ping(self) -> None:
        """
        Ping to check the availability of the redis server
        """
        try:
            self.redis.ping()
        except rexc.AuthenticationError as e:
            logger_cache.error("Redis server authentication failed %s", repr(e))
            raise AggravatedException("Redis server authentication failed", err.ERROR_CACHE_AUTH_FAILED) from e
        except rexc.ConnectionError as e:
            logger_cache.error("Redis server is unavailable %s", repr(e))
            raise AggravatedException("Redis server is unavailable", err.ERROR_CACHE_NOT_REACHABLE) from e



    def set(self, key: str, value: str|list|dict, ttl: int, nx: bool = False) -> bool:
        """
        Set a key/value in the redis server.

        :param key: key of the value
        :type key: str
        :param value: value to store, if not a string, will be serialize as a json before
        :type value: str | list | dict
        :param ttl: time to live of this key/value, in seconds
        :type ttl: int
        :param nx: when True, only set if the key does not already exist (SET NX). Returns False if the key was already held.
        :type nx: bool
        :raises BugException: Value given is not a string nor json serializable
        :return: True if the value has been successfully stored, False if nx=True and key already exists
        :rtype: bool
        """
        if not isinstance(value, str):
            try:
                value = json_dumps(value)
            except TypeError as e:
                logger_cache.error("Data to store in cache not jsonable: %s", e)
                raise BugException("Data to store in cache not jsonable", err.ERROR_CACHE_DATA_NOT_JSON) from e

        if ttl < 1:
            #redis.set() raise redis.exceptions.ResponseError if time is 0 or less
            logger_cache.error("TTL for redis is below 1: %s", ttl)
            raise BugException(f"TTL for redis is below 1: {ttl}", err.ERROR_CACHE_TTL_BELOW_0)

        try:
            result = self.redis.set(name=key, value=value, ex=ttl, nx=nx)
        except rexc.ResponseError as e:
            logger_cache.error("Error when setting data in redis: %s", e)
            raise BugException("Error when setting data in redis", err.ERROR_CACHE_RESPONSE_ERROR) from e

        if nx and result is None:
            logger_cache.info("Key '%s' already exists (nx=True), not set", key)
            return False

        logger_cache.info("Set cached value '%s' for key '%s'", _loggable(key, value), key)
        return True

    def get(self, key: str, expected_type: Type[str]|Type[list]|Type[dict]) -> str|list|dict|None:
        """
        Get the value stored in redis. The type of value expected must be given to be sure
        to return the correct data.

        :param key: key name of the value
        :type key: str
        :param expected_type: type of value expected
        :type expected_type: Type[str] | Type[list] | Type[dict]
        :raises BugException: If expecting a list or dict but the value is not a json
        :return: The value or None if the key does not exist.
        :rtype: str|list|dict|None
        """

        result_str = cast(str|None, self.redis.get(key))
        if result_str is not None:
            logger_cache.info("Get cached value '%s' for key '%s'", _loggable(key, result_str), key)
            #If we expect a string directly return it
            if expected_type == str:
                return result_str

            #If we expect a list or dict, the result_str is a json
            try:
                result: list|dict = json_loads(result_str)
            except (TypeError, JSONDecodeError) as e:
                raise BugException("list/dict stored in redis is not a Json", err.ERROR_CACHE_DATA_NOT_JSON) from e
            return result
        logger_cache.info("Get no value for key '%s'", key)
        return None

    def pop(self, key: str, expected_type: Type[str]|Type[list]|Type[dict]) -> str|list|dict|None:
        """
        Get the value stored in redis and delete it, atomically (GETDEL, needs REDIS 6.2).
        Useful for single use values, only one caller can get it.

        :param key: key name of the value
        :type key: str
        :param expected_type: type of value expected
        :type expected_type: Type[str] | Type[list] | Type[dict]
        :raises BugException: If expecting a list or dict but the value is not a json
        :return: The value or None if the key does not exist.
        :rtype: str|list|dict|None
        """
        result_str = cast(str|None, self.redis.getdel(key))
        if result_str is None:
            logger_cache.info("Pop no value for key '%s'", key)
            return None
        logger_cache.info("Pop cached value '%s' for key '%s'", result_str, key)
        if expected_type == str:
            return result_str
        try:
            result: list|dict = json_loads(result_str)
        except (TypeError, JSONDecodeError) as e:
            raise BugException("list/dict stored in redis is not a Json", err.ERROR_CACHE_DATA_NOT_JSON) from e
        return result

    def hashset(self, key:str, data: dict, ttl: int) -> bool:
        """
        Create or update a hash in redis.
        A hash contains a dict where value can be updated without
        giving the whole dict, only the key/value needed.
        
        (e.g. update the key last_connection for user session).

        If your dict data won't be modified, prefered set() method

        If ttl is 0 or less, the expiration will not be set or updated.

        :param key: _description_
        :type key: str
        :param data: _description_
        :type data: dict
        :param ttl: _description_
        :type ttl: int
        """
        logger_cache.info("Hashset cached for key '%s'", key)
        if ttl > 0:
            #HSET and EXPIRE in one transaction: never a hash without TTL
            pipe = self.redis.pipeline(transaction=True)
            pipe.hset(key, mapping=data)
            pipe.expire(key, ttl)
            pipe.execute()
        else:
            self.redis.hset(key, mapping=data)
        logger_cache.info("Hashset cached value '%s' for key '%s'", _loggable(key, data), key)
        return True

    def hashget(self, key:str) -> dict|None:
        """
        Return the whole dict of a hash

        :param key: _description_
        :type key: str
        :return: _description_
        :rtype: dict|None
        """
        logger_cache.info("Hashget cached for key '%s'", key)
        ret = cast(dict|None, self.redis.hgetall(key))
        if ret:
            logger_cache.info("Hashget cached value '%s' for key '%s'", _loggable(key, ret), key)
        else:
            logger_cache.info("Hashget no cached value for key '%s'", key)
        return ret


    def hash_incr(self, key: str, field: str, amount: int = 1) -> int:
        """
        Atomically increment an integer field of a hash (HINCRBY).
        The field is created with 0 before incrementing if missing.

        :param key: key of the hash
        :type key: str
        :param field: field of the hash to increment
        :type field: str
        :param amount: value to add, defaults to 1
        :type amount: int
        :return: the new value of the field
        :rtype: int
        """
        ret = cast(int, self.redis.hincrby(key, field, amount))
        logger_cache.info("Hash field '%s' of key '%s' incremented to %s", field, key, ret)
        return ret

    def hash_incr_if_exists(self, key: str, field: str, amount: int = 1) -> int | None:
        """
        Atomically increment an integer field of a hash, only if the hash exists.
        Unlike hash_incr, never creates a hash (which would have no TTL).

        :param key: key of the hash
        :type key: str
        :param field: field of the hash to increment
        :type field: str
        :param amount: value to add, defaults to 1
        :type amount: int
        :return: the new value of the field, None if the hash does not exist
        :rtype: int | None
        """
        ret = self.redis.eval(_LUA_HINCR_IF_EXISTS, 1, key, field, amount)  # type: ignore [no-untyped-call]
        if ret is None:
            logger_cache.info("Hash '%s' does not exist, field '%s' not incremented", key, field)
            return None
        logger_cache.info("Hash field '%s' of key '%s' incremented to %s", field, key, ret)
        return int(cast(int, ret))

    def incr(self, key: str, ttl: int) -> int:
        """
        Atomically increment a counter. The TTL is only set when the counter is created,
        so the counter lives for a fixed window starting at the first increment.

        SET NX EX and INCR are sent in one transaction: the counter can never exist without TTL
        (a counter without TTL would block the user forever).

        :param key: key of the counter
        :type key: str
        :param ttl: time to live of the counter, in seconds, set at creation
        :type ttl: int
        :raises BugException: ttl below 1
        :return: the new value of the counter
        :rtype: int
        """
        if ttl < 1:
            logger_cache.error("TTL for redis is below 1: %s", ttl)
            raise BugException(f"TTL for redis is below 1: {ttl}", err.ERROR_CACHE_TTL_BELOW_0)
        pipe = self.redis.pipeline(transaction=True)
        pipe.set(key, 0, ex=ttl, nx=True)
        pipe.incr(key)
        ret = int(pipe.execute()[1])
        logger_cache.info("Counter '%s' incremented to %s", key, ret)
        return ret

    def decr_if_exists(self, key: str) -> int:
        """
        Atomically decrement a counter, only if it still exists (never creates a counter without TTL)

        :param key: key of the counter
        :type key: str
        :return: the new value of the counter, 0 if it does not exist
        :rtype: int
        """
        ret = int(cast(int, self.redis.eval(_LUA_DECR_IF_EXISTS, 1, key)))  # type: ignore [no-untyped-call]
        logger_cache.info("Counter '%s' decremented to %s", key, ret)
        return ret

    # -- Sorted-set helpers --------------------------------------------------

    def zset_add(self, zset_key: str, member: str, score: float) -> None:
        """
        Add (or update) a member in a sorted set with the given score.

        :param zset_key: name of the sorted set
        :param member: member value (e.g. "user_session:<uuid>")
        :param score: score used for ordering (e.g. a Unix timestamp)
        """
        self.redis.zadd(zset_key, {member: score})
        logger_cache.debug("zadd %s -> member=%s score=%s", zset_key, member, score)

    def zset_remove(self, zset_key: str, *members: str) -> int:
        """
        Remove one or more members from a sorted set.

        :return: number of members actually removed
        """
        removed = cast(int, self.redis.zrem(zset_key, *members))
        logger_cache.debug("zrem %s -> members=%s removed=%d", zset_key, members, removed)
        return removed

    def zset_add_in_window(self, zset_key: str, now: float, window: int) -> int:
        """
        Record an event at `now` in a sliding window and return the number of events of the last `window` seconds,
        this one included. One transaction (MULTI/EXEC): events older than the window are removed, the event is added,
        and the whole set expires `window` seconds after this last event, so it never stays without expiry.

        :param zset_key: name of the sorted set
        :type zset_key: str
        :param now: time of the event, Unix timestamp
        :type now: float
        :param window: length of the window in seconds
        :type window: int
        :raises BugException: If the window is below 1
        :return: number of events in the window, this one included
        :rtype: int
        """
        if window < 1:
            logger_cache.error("Window for redis is below 1: %s", window)
            raise BugException(f"Window for redis is below 1: {window}", err.ERROR_CACHE_TTL_BELOW_0)
        pipe = self.redis.pipeline(transaction=True)
        pipe.zremrangebyscore(zset_key, "-inf", now - window)
        pipe.zadd(zset_key, {f"{now}:{uuid4().hex}": now}) #Unique member: two events at the same time are both counted
        pipe.zcard(zset_key)
        pipe.expire(zset_key, window)
        count = cast(int, pipe.execute()[2])
        logger_cache.debug("Event in window %s (%ss): %d events", zset_key, window, count)
        return count

    def exists(self, key: str) -> bool:
        """
        Return True if the key exists

        :param key: the key
        :type key: str
        :rtype: bool
        """
        return bool(self.redis.exists(key))

    def zset_count(self, zset_key: str) -> int:
        """
        Return the total number of members in a sorted set
        """
        return cast(int, self.redis.zcard(zset_key))

    def zset_revrange(self, zset_key: str, start: int, stop: int) -> list[str]:
        """
        Return members of a sorted set by descending score, between ranks start and stop.

        Members are normalised to ``str`` (the underlying client may return bytes).

        :param zset_key: name of the sorted set
        :param start: first rank to return (0-based, inclusive)
        :param stop: last rank to return (inclusive; -1 for the end)
        :return: members ordered by descending score
        """
        raw = cast(list, self.redis.zrevrange(zset_key, start, stop))
        return [m.decode("utf-8") if isinstance(m, bytes) else str(m) for m in raw]

    def zset_paginate_hashes(
        self,
        first: int = 0,
        last: int = 0,
        sort_by: str | None = None,
        sort_order: str | None = None
    ) -> tuple[int, list[dict]]:
        """
        Paginate through hash keys referenced in a sorted set.

        When *sort_by* matches a field that has a dedicated sorted-set
        index (see :pyattr:`SORT_FIELD_TO_ZSET`), that index is used
        instead — still fully redis-side, no Python sort needed.

        Only when *sort_by* has **no** matching sorted-set index does
        the method fall back to fetching all hashes and sorting in memory.

        :param first: offset of the first item to return
        :param last: index of the last item (inclusive).
        :param sort_by: hash field to sort on.  None means use the
            sorted-set score (fast path).  Any other value triggers the
            in-memory fallback only if no dedicated index exists.
        :param sort_order: "asc" or "desc" (default "desc")
        :param include_fields: comma-separated list of hash fields to keep
            in each returned dict (None = return all fields)
        :return: (total_count, page_items)
        """
        logger_cache.info("zset_paginate_hashes first=%s last=%s sort_by=%s sort_order=%s", first, last, sort_by, sort_order)
        # set default zset key
        zset_key_default = cs.ZSET_USER_SESSIONS_ACTIVITY
        total_count = cast(int, self.redis.zcard(zset_key_default))

        if total_count == 0:
            return 0, []
        if sort_order is None:
            sort_order = "desc"

        reverse = sort_order == "desc"

        # Resolve which sorted set to query for ordering.
        # If sort_by matches a dedicated index, use it (redis-side fast path).
        resolved_zset: str | None = None
        if sort_by is not None:
            resolved_zset = SORT_FIELD_TO_ZSET.get(sort_by)

        # ----- Fast path: sort by sorted-set score (redis-side) -----
        if sort_by is None or resolved_zset is not None:
            effective_zset = resolved_zset if resolved_zset is not None else zset_key_default

            if last:
                count = last - first + 1
            else:
                count = total_count

            sorted_keys: list[str] = cast(
                list[str],
                self.redis.zrange(
                    effective_zset,
                    start=first,
                    end=first + count - 1,
                    desc=reverse,
                ),
            )
            if not sorted_keys:
                return total_count, []
            items = self._pipeline_hgetall(sorted_keys)

        else:
            # ----- Slow path: no dedicated index, in-memory fallback ----- TODO: useless part?
            # Retrieve ALL member keys from the sorted set
            all_keys: list[str] = cast(
                list[str],
                self.redis.zrange(zset_key_default, start=0, end=-1),
            )

            if not all_keys:
                return total_count, []

            # Retrieve ALL corresponding hashes in a single pipeline round-trip
            items = self._pipeline_hgetall(all_keys)

            # Sort in memory on the requested field
            items.sort(key=lambda d: d.get(sort_by, ""), reverse=reverse)

            # Paginate
            if last:
                items = items[first:last + 1]

        logger_cache.info(
            "zset_paginate_hashes: total=%d page_size=%d", total_count, len(items),
        )
        return total_count, items

    def _pipeline_hgetall(self, keys: list[str]) -> list[dict]:
        """
        Fetch multiple hashes in a single Redis round-trip.

        Keys whose hash no longer exists (e.g. expired) are silently
        skipped **and their orphaned entries are removed from the
        sorted-set indexes** (lazy cleanup).  The Redis key itself is
        injected into each returned dict under the
        :pyattr:`cs.SESSION_KEY` field.

        :param keys: list of Redis hash keys
        :return: list of non-empty hash dicts
        """
        pipe = self.redis.pipeline(transaction=False)
        for key in keys:
            pipe.hgetall(key)
        raw_results = pipe.execute()

        items: list[dict] = []
        orphaned_keys: list[str] = []
        data: dict
        for key, data in zip(keys, raw_results):
            if data:
                data.pop(cs.SESSION_SENSITIVE)
                data[cs.SESSION_KEY] = key
                items.append(data)
            else:
                orphaned_keys.append(key)

        # Lazy cleanup: remove sorted-set entries whose hash has expired
        if orphaned_keys:
            cleanup_pipe = self.redis.pipeline(transaction=False)
            for key in orphaned_keys:
                cleanup_pipe.zrem(cs.ZSET_USER_SESSIONS_ACTIVITY, key)
                cleanup_pipe.zrem(cs.ZSET_USER_SESSIONS_UID, key)
                cleanup_pipe.zrem(cs.ZSET_USER_SESSIONS_DOMAIN, key)
            cleanup_pipe.execute()
            logger_cache.info(
                "_pipeline_hgetall: cleaned up %d orphaned sorted-set entries",
                len(orphaned_keys),
            )
        return items

    def delete(self, *keys: str) -> int:
        """
        Delete all the key given

        :return: the number of deletion made
        :rtype: int
        """

        ret = cast(int, self.redis.delete(*keys))
        logger_cache.info("Delete cached value for keys '%s'", keys)

        return ret

    def lock_acquire(self, keys: list[str], token: str, ttl_ms: int) -> bool:
        """
        Take the locks of all the keys for ttl_ms milliseconds, or none if one is already held (atomic).

        :param keys: Lock keys, at least one, all under rk.LOCK ("lock:"): a lock never touches a data key
        :param token: Value identifying the holder, needed to release or refresh the locks
        :param ttl_ms: Time to live of the locks, in milliseconds: they expire if the holder dies
        :return: True if the locks were taken, False if one of them is held
        """
        if not keys or any(not key.startswith(rk.LOCK) or key == rk.LOCK for key in keys):
            raise BugException(f"Lock keys must be under {rk.LOCK}: {keys}", err.ERROR_CACHE_LOCK_KEY_INVALID)
        if ttl_ms < 1:
            raise BugException(f"Lock needs a TTL above 0: {ttl_ms}", err.ERROR_CACHE_TTL_BELOW_0)
        got = bool(self.redis.eval(_LUA_LOCK_ACQUIRE, len(keys), *keys, token, ttl_ms))  # type: ignore [no-untyped-call]
        logger_cache.debug("Lock %s %s", keys, "taken" if got else "busy")
        return got

    def lock_release(self, keys: list[str], token: str) -> int:
        """
        Release the locks of the keys still held with token (atomic). A lock expired, or taken by someone else
        since, is left alone.

        :return: Number of locks released
        """
        if not keys:
            return 0
        released = int(cast(int, self.redis.eval(_LUA_LOCK_RELEASE, len(keys), *keys, token)))  # type: ignore [no-untyped-call]
        logger_cache.debug("Lock %s released: %s", keys, released)
        return released

    def lock_refresh(self, keys: list[str], token: str, ttl_ms: int) -> int:
        """
        Extend to ttl_ms the locks of the keys still held with token (atomic), for a holder working longer than the TTL.

        :return: Number of locks extended: fewer than the keys means some were lost
        """
        if not keys:
            return 0
        return int(cast(int, self.redis.eval(_LUA_LOCK_REFRESH, len(keys), *keys, token, ttl_ms)))  # type: ignore [no-untyped-call]

    def exists_each(self, keys: list[str]) -> list[bool]:
        """
        Tell for each key if it exists, in one round trip

        :return: One boolean per key, in the same order
        """
        if not keys:
            return []
        pipe = self.redis.pipeline(transaction=False)
        for key in keys:
            pipe.exists(key)
        return [bool(found) for found in pipe.execute()]


    def revoke_user_sessions_by_uid(self, uids: list[str], exclude_keys: list[str] | None = None) -> int:
        """
        Revoke all cache sessions that belong to the given UIDs.
        Not using delete because we need to remove the session keys from the sorted-set indexes as well.

        For each member of every session sorted-set, the corresponding hash is
        inspected.  When its uid field matches one of the requested UIDs the
        hash key is collected.  Then all matching hash keys are deleted and removed
        from every sorted-set index in a single pipeline round-trip.

        :param uids: list of user UIDs whose sessions must be revoked
        :type uids: list[str]
        :param exclude_keys: session keys to keep (e.g. the current session of the user)
        :type exclude_keys: list[str] | None
        :return: number of session hashes deleted
        :rtype: int
        """
        uid_set = set(uids)
        excluded = set(exclude_keys or [])

        # Retrieve all session keys from the activity sorted-set (canonical index)
        all_keys: list[str] = cast(
            list[str],
            self.redis.zrange(cs.ZSET_USER_SESSIONS_ACTIVITY, start=0, end=-1),
        )

        if not all_keys:
            logger_cache.info("revoke_user_sessions_by_uid: no active sessions found")
            return 0

        # Fetch all hashes in one pipeline round-trip
        pipe = self.redis.pipeline(transaction=False)
        for key in all_keys:
            pipe.hget(key, cs.USER_UID)
        uid_values: list[str | None] = pipe.execute()

        # Collect keys whose uid matches the requested set
        keys_to_revoke: list[str] = [
            key
            for key, uid_val in zip(all_keys, uid_values)
            if uid_val in uid_set and key not in excluded
        ]

        if not keys_to_revoke:
            logger_cache.info("revoke_user_sessions_by_uid: no sessions found for uids %s", uids)
            return 0

        # Delete hash keys and remove from all sorted-set indexes in one pipeline
        pipe = self.redis.pipeline(transaction=False)
        for key in keys_to_revoke:
            pipe.delete(key)
            pipe.zrem(cs.ZSET_USER_SESSIONS_ACTIVITY, key)
            pipe.zrem(cs.ZSET_USER_SESSIONS_UID, key)
            pipe.zrem(cs.ZSET_USER_SESSIONS_DOMAIN, key)
        pipe.execute()

        logger_cache.info(
            "revoke_user_sessions_by_uid: revoked %d session(s) for uids %s",
            len(keys_to_revoke), uids,
        )
        return len(keys_to_revoke)

    def revoke_user_sessions_by_key(self, redis_keys: list[str]) -> int:
        """
        Revoke cache sessions identified by their Redis keys directly.

        Each key is deleted along with its entry in every sorted-set index
        in a single pipeline round-trip.

        :param redis_keys: list of Redis hash keys to revoke (e.g. ``user_session:<uuid>``)
        :type redis_keys: list[str]
        :return: number of session hashes deleted
        :rtype: int
        """
        if not redis_keys:
            logger_cache.info("revoke_user_sessions_by_key: no keys provided")
            return 0

        # Delete hash keys and remove from all sorted-set indexes in one pipeline
        # Each key produces 4 commands: delete, zrem×3
        pipe = self.redis.pipeline(transaction=False)
        for key in redis_keys:
            pipe.delete(key)
            pipe.zrem(cs.ZSET_USER_SESSIONS_ACTIVITY, key)
            pipe.zrem(cs.ZSET_USER_SESSIONS_UID, key)
            pipe.zrem(cs.ZSET_USER_SESSIONS_DOMAIN, key)
        results = pipe.execute()

        # Count actually deleted keys by inspecting the delete result
        # (every 4th result starting at index 0)
        revoked_count = sum(
            1 for i in range(0, len(results), 4) if results[i]
        )

        logger_cache.info(
            "revoke_user_sessions_by_key: revoked %d session(s) for keys %s",
            revoked_count, redis_keys,
        )
        return revoked_count

    def revoke_user_sessions_by_activity(self, timestamp: int) -> int:
        """
        Revoke all cache sessions whose last activity score is older than
        (i.e. less than or equal to) the given Unix timestamp.

        Uses ``ZRANGEBYSCORE`` on the activity sorted set to find members
        with a score between ``-inf`` and *timestamp* (inclusive).
        Then deletes the corresponding hash keys and removes the members
        from every sorted-set index in a single pipeline round-trip.

        :param timestamp: Unix timestamp.  Sessions with a
            last-activity score ≤ this value are considered inactive.
        :type timestamp: int
        :return: number of session hashes deleted
        :rtype: int
        """
        # Find all session keys whose activity score <= timestamp
        keys_to_revoke: list[str] = cast(
            list[str],
            self.redis.zrangebyscore(
                cs.ZSET_USER_SESSIONS_ACTIVITY,
                min="-inf",
                max=timestamp,
            ),
        )

        if not keys_to_revoke:
            logger_cache.info(
                "revoke_user_sessions_by_activity: no sessions older than %d",
                timestamp,
            )
            return 0

        # Delete hash keys and remove from all sorted-set indexes in one pipeline.
        # zremrangebyscore handles the activity set in bulk; the UID and domain
        # sets are cleaned up per-key since they share the same member names.
        pipe = self.redis.pipeline(transaction=False)
        for key in keys_to_revoke:
            pipe.delete(key)
            pipe.zrem(cs.ZSET_USER_SESSIONS_UID, key)
            pipe.zrem(cs.ZSET_USER_SESSIONS_DOMAIN, key)
        pipe.zremrangebyscore(cs.ZSET_USER_SESSIONS_ACTIVITY, "-inf", timestamp)
        results = pipe.execute()

        # Count actually deleted keys by inspecting the delete result
        # (every 3rd result starting at index 0, one delete + two zrem per key)
        revoked_count = sum(
            1 for i in range(0, len(results) - 1, 3) if results[i]
        )

        logger_cache.info(
            "revoke_user_sessions_by_activity: revoked %d session(s) older than %d",
            revoked_count, timestamp,
        )
        return revoked_count

    def close(self) -> None:
        """
        Close the client. With a shared pool, the connection goes back to the pool.
        """
        self.redis.close()
