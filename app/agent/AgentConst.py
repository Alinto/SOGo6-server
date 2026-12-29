"""Process-wide constants for the Agent.

Tunable knobs live in ``ProcessSetting`` as ``SOGO_P_AGENT_*`` (env-overridable
at deploy time). The values defined here are infra invariants - cache key
prefixes, lock identifiers - that should never change without a coordinated
migration of existing data.
"""
from app.utils import redis_keys as rk  # every Redis key is declared there

JOB_STATE_KEY_PREFIX: str = rk.JOB_STATE
JOB_STATE_INDEX_USER: str = rk.JOB_INDEX_USER
JOB_STATE_INDEX_PENDING: str = rk.JOB_INDEX_PENDING
JOB_STATE_INDEX_SCHEDULE: str = rk.JOB_INDEX_SCHEDULE

JOB_RECOVERY_LOCK_KEY: str = rk.LOCK_JOB_RECOVERY
JOB_RECOVERY_LOCK_TTL_SECONDS: int = 60

# Single-instance guard for Celery Beat: only the holder of this lock schedules.
# TTL refreshed by a heartbeat thread while beat runs; lapses if the holder crashes.
BEAT_LOCK_KEY: str = rk.LOCK_AGENT_BEAT
BEAT_LOCK_TTL_SECONDS: int = 60

# Prefix of the lock that serialises enqueues of the same job for the same scope.
# The key itself is built by ``JobState.concurrency_lock_key``. TTL is set per-job
# at acquisition time so a worker crash doesn't leave the slot blocked forever.
JOB_CONCURRENCY_LOCK_PREFIX: str = rk.LOCK_JOB_CONCURRENCY
