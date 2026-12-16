import threading

from redis import ConnectionPool

from app.config.settings.ProcessSetting import process_config
from app.manager.agent.ClientAgent import ClientAgent
from app.manager.cache.ClientRedis import ClientRedis
from app.utils import exceptions as exc

cache_client: ClientRedis|None = None
agent_client: ClientAgent|None = None

#Redis connection pools of this worker process, by client_cache flag
_cache_pools: dict[bool, ConnectionPool] = {}
_cache_pools_lock = threading.Lock()


def _get_cache_pool(client_cache: bool) -> ConnectionPool:
    """
    Return the Redis connection pool of this worker, created at first use.
    redis-py pools are thread safe and reset themselves after a fork.
    """
    pool = _cache_pools.get(client_cache)
    if pool is None:
        with _cache_pools_lock:
            pool = _cache_pools.get(client_cache)
            if pool is None:
                redis_conf = process_config.get_redis_settings()
                pool = ClientRedis.build_pool(redis_conf["url_str"], redis_conf["resp3"], client_cache)
                _cache_pools[client_cache] = pool
    return pool

def sogo_cache(client_cache: bool = False) -> ClientRedis:
    """
    Return a cache client. Its connection comes from the pool shared by the worker:
    calling close() on it gives the connection back to the pool, nothing is reopened per call.

    :param client_cache: use the client side cache (RESP3), shared by the whole worker.
                         Off by default: redis-py only processes an invalidation when the connection
                         that read the key is used again, so a value changed by another worker
                         (revoked session, rate-limit counter, MFA session) could be served stale.
                         Only turn it on for data where a stale read is harmless.
    :type client_cache: bool
    """
    return ClientRedis(connection_pool=_get_cache_pool(client_cache))

def set_cache(new_cache: ClientRedis) -> None:
    """
    Set the cache, will be the same for all requests of this worker
    """
    global cache_client # pylint: disable=global-statement
    cache_client = new_cache

def sogo_agent() -> ClientAgent:
    """Return the agent client. Set by ``run.py`` at process start."""
    if isinstance(agent_client, ClientAgent):
        return agent_client
    raise exc.AggravatedException("Agent client not instantiated when needed")

def set_agent(new_client: ClientAgent) -> None:
    """Set the agent client, shared by all requests of this worker."""
    global agent_client # pylint: disable=global-statement
    agent_client = new_client
