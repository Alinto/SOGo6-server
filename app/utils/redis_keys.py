"""
Every Redis key of SOGo, in one place.

Redis has one flat key space shared by all the features (and by Celery). Two features would read or overwrite
each other's data if the key of one could be built by the other. To prevent it:

* every key or key prefix is declared here, and only here;
* no entry is the start of another one (tests/test_utils/test_redis_keys.py checks it), except a namespace and
  its children (NAMESPACES): e.g. if "jobstate:" + job id and "jobstate:index:user:" + uid both existed, a job id
  "index:user:alice" sent by a client would reach the job index of alice;
* a part taken from a request (draft key, job id...) is checked against its expected format before it is used
  in a key;
* every lock is under LOCK: ClientRedis.lock_acquire refuses any other key, so a lock never blocks or touches data.

An entry ending with ":" is a prefix, followed by an id; the others are whole keys.
"""

# ----- Namespaces: never used alone, only through their children below -----
LOCK = "lock:"
MFA = "mfa:"          # values never written in the logs (ClientRedis._MASKED_KEY_PREFIXES)

NAMESPACES: tuple[str, ...] = (LOCK, MFA)

# ----- Sessions -----
USER_SESSION = "user_session:"                     # + session id: hash of a user session
ADMIN_SESSION = "admin_session:"                   # + session id: hash of an admin session
ZSET_USER_SESSIONS_ACTIVITY = "user_sessions:activity"   # members: USER_SESSION keys, score: last seen
ZSET_USER_SESSIONS_UID = "user_sessions:uid"             # members: USER_SESSION keys, score from the uid
ZSET_USER_SESSIONS_DOMAIN = "user_sessions:domain"       # members: USER_SESSION keys, score from the domain

# ----- Login and SSO -----
LOGIN_FAIL = "login_fail:"                         # + login: sorted set of the failure times
LOGIN_BLOCK = "login_block:"                       # + login: the login is blocked while it exists
SSO_STATE = "sso_state:"                           # + state: SSO login in progress
SSO_TOKEN_CHECK = "sso_token_check:"               # + kind:sha256 of the access token: token checked valid

# ----- MFA -----
MFA_SESSION = "mfa:session:"                       # + id: MFA challenge in progress
MFA_ENROLL = "mfa:enroll:"                         # + uid: enrollment in progress
MFA_TOTP_USED = "mfa:totp_used:"                   # + uid:code: TOTP code already used
MFA_RL_USER = "mfa:rl:user:"                       # + uid: rate limit per user
MFA_RL_USER_DAY = "mfa:rl:user_day:"               # + uid: rate limit per user and day
MFA_RL_IP = "mfa:rl:ip:"                           # + ip: rate limit per IP

# ----- Agent (jobs) -----
JOB_STATE = "jobstate:"                            # + job id (uuid): state of a job
JOB_INDEX_USER = "jobindex:user:"                  # + uid: sorted set of the jobs of a user
JOB_INDEX_PENDING = "jobindex:pending"             # sorted set of the jobs not started yet
JOB_INDEX_SCHEDULE = "jobindex:schedule:"          # + schedule name: sorted set of the jobs of a schedule

# ----- Calendar -----
REMINDER_EMAIL_LAST_RUN = "calendar:reminder:email:last_run"

# ----- Startup -----
INIT = "init:"                                     # + pid: this process is initializing SOGo

# ----- Sharing -----
SHARE_ANYONE = "share_anyone:"                     # + module:sha256(viewer uid, owner uid): directory answer for "anyone"
                                                   #   ("-" owner not visible, "*" resource, "d:<domain>" visible), AnyoneChecker

# ----- Locks (see app/manager/cache/RedisLock.py) -----
LOCK_RESOURCE = "lock:resource:"                   # + resource uid: booking of a resource
LOCK_DRAFT = "lock:draft:"                         # + tmp_draft key: a request is changing the draft
LOCK_SYNC = "lock:sync:"                           # + calendar key: sync of an ICS calendar
LOCK_SSO_REFRESH = "lock:sso_refresh:"             # + session id: refresh of the SSO access token
LOCK_JOB_CONCURRENCY = "lock:job_concurrency:"     # + job name:uid: a job of this name runs for this user
LOCK_JOB_RECOVERY = "lock:job_recovery"            # recovery of the orphan jobs at the start of a worker
LOCK_AGENT_BEAT = "lock:agent_beat"                # only one agent beat schedules the jobs
