"""Agent entrypoints: ``poetry run agent`` (worker) and ``poetry run agent-beat`` (scheduler)."""
from __future__ import annotations

import threading

from app.agent.AgentConst import BEAT_LOCK_KEY, BEAT_LOCK_TTL_SECONDS
from app.agent.Agent import agent
from app.agent.jobs.JobRecovery import JobRecovery
from app.config.init_config import init_infra, JobLogContext
from app.manager.cache.RedisLock import redis_lock
from app.service import set_cache
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_agent


def main() -> None:
    """Boot the agent worker.

    The worker does not build a ``ClientAgent``: running jobs reach the large store
    through ``agent.get_large_store()`` and never need the Flask-side facade.
    """
    logger_agent.info("Starting SOGo Agent")
    cache, persistency = init_infra()
    set_cache(cache)
    job_log_context = JobLogContext()
    agent.register_lifecycle_hooks(persistency, cache,
                                   on_job_start=job_log_context.start, on_job_end=job_log_context.end)
    JobRecovery(agent, persistency, cache).reconcile_orphans()
    logger_agent.info("SOGo Agent ready, entering worker loop")
    agent.start_worker()


def beat() -> None:
    """Boot the Celery Beat scheduler, guarded so only one instance is ever active.

    Holds a Redis lock with a TTL, extended from a background thread while beat runs; if another beat already
    holds it, this process exits without scheduling. The lock expires if the holder crashes, so another instance
    can take over.
    """
    logger_agent.info("Starting SOGo Agent Beat")
    cache, _ = init_infra()
    set_cache(cache)
    ttl: int = BEAT_LOCK_TTL_SECONDS
    try:
        with redis_lock(BEAT_LOCK_KEY, ttl=ttl, wait=0, cache=cache) as held:
            if held is None:  # never: there is one key
                return
            stop: threading.Event = threading.Event()

            def _refresh_lock() -> None:
                # Keep the lock alive while beat runs; if beat dies, the TTL lets it lapse.
                while not stop.wait(ttl / 2):
                    if not held.refresh():
                        logger_agent.error("agent-beat lost its lock %s: another instance may schedule too", BEAT_LOCK_KEY)

            heartbeat: threading.Thread = threading.Thread(target=_refresh_lock, daemon=True)
            heartbeat.start()
            try:
                agent.start_beat()
            finally:
                stop.set()
    except RequestException as e:
        if e.error != err.ERROR_CACHE_LOCK_BUSY:
            raise
        logger_agent.error("Another agent-beat instance is already running; exiting.")


if __name__ == "__main__":
    main()
