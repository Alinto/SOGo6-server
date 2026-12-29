"""
Loggers of SOGo, one per part of the application (sogolog.<name>), written on the standard output.

Their levels and the traced users are changed at runtime (set_logger_levels, set_traces), without
restarting the workers: see app.config.settings.DebugSettings for where they come from.

Every record carries the uid and the domain of the current request or job (set_log_context),
so the logs of one user or one domain can be found with grep.
A traced user gets the levels of its trace on top of the normal ones, only during its requests and jobs.
"""
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from logging import (CRITICAL, DEBUG, ERROR, INFO, NOTSET, WARNING, Logger, LogRecord,
                     basicConfig, getLogger, getLogRecordFactory, setLogRecordFactory, setLoggerClass)
from typing import Any

LOG_PREFIX = "sogolog"
LOG_FORMAT = ("%(asctime)s <%(process)s> [%(levelname)s][%(name)s][uid=%(uid)s domain=%(domain)s]"
              "[%(filename)s:%(funcName)s:%(lineno)d]: %(message)s")

# Levels an administrator can give to a logger, by name
LOG_LEVELS: dict[str, int] = {"DEBUG": DEBUG, "INFO": INFO, "WARNING": WARNING, "ERROR": ERROR, "CRITICAL": CRITICAL}

# Value of uid/domain in a record written outside a request or a job, or by an anonymous user
NO_CONTEXT = "-"


@dataclass(frozen=True)
class LogTrace:
    """
    Trace of one user: levels of the loggers during its requests and jobs, until expires_at
    """
    expires_at: datetime
    # Full logger name (sogolog.imap) -> level
    levels: dict[str, int] = field(default_factory=dict)


# Context of the current request or job. Contextvars so each thread/greenlet has its own
_log_uid: ContextVar[str] = ContextVar("sogo_log_uid", default=NO_CONTEXT)
_log_domain: ContextVar[str] = ContextVar("sogo_log_domain", default=NO_CONTEXT)
# Levels of the trace of the current user, None if it is not traced
_trace_levels: ContextVar[dict[str, int] | None] = ContextVar("sogo_trace_levels", default=None)

# Traces of the process, by uid. set_traces swaps in a new dict (one assignment) so a thread never reads a half-built one
class _Traces:
    by_uid: dict[str, LogTrace] = {}


class SogoLogger(Logger):
    """
    Logger also enabled for the levels traced for the user of the current request or job.
    For a user without trace, it costs one contextvar read more than a standard logger.
    """
    def isEnabledFor(self, level: int) -> bool:
        if super().isEnabledFor(level):
            return True
        if self.disabled:
            return False
        trace = _trace_levels.get()
        return trace is not None and level >= trace.get(self.name, CRITICAL + 1)


_base_record_factory = getLogRecordFactory()

def _record_factory(*args: Any, **kwargs: Any) -> LogRecord:
    """
    Add the uid and domain of the current request or job to every record
    """
    record = _base_record_factory(*args, **kwargs)
    record.uid = _log_uid.get()
    record.domain = _log_domain.get()
    return record

setLogRecordFactory(_record_factory)
basicConfig(format=LOG_FORMAT, level=WARNING)

# Must be set before creating the SOGo loggers, and only for them: other libraries keep their own class
setLoggerClass(SogoLogger)
logger            = getLogger(LOG_PREFIX)
logger_api        = getLogger(f"{LOG_PREFIX}.api")
logger_usersource = getLogger(f"{LOG_PREFIX}.usersource")
logger_config     = getLogger(f"{LOG_PREFIX}.config")
logger_auth       = getLogger(f"{LOG_PREFIX}.auth")
logger_sql        = getLogger(f"{LOG_PREFIX}.sql")
logger_imap       = getLogger(f"{LOG_PREFIX}.imap")
logger_sieve      = getLogger(f"{LOG_PREFIX}.sieve")
logger_cache      = getLogger(f"{LOG_PREFIX}.cache")
logger_mail_server = getLogger(f"{LOG_PREFIX}.mailserver")
logger_mail_outgoing = getLogger(f"{LOG_PREFIX}.mailoutgoing")
logger_user_profile = getLogger(f"{LOG_PREFIX}.userprofile")
logger_calendar = getLogger(f"{LOG_PREFIX}.calendar")
logger_agent = getLogger(f"{LOG_PREFIX}.agent")
logger_contact = getLogger(f"{LOG_PREFIX}.contact")
logger_ldap = getLogger(f"{LOG_PREFIX}.ldap")
logger_dav = getLogger(f"{LOG_PREFIX}.dav")
logger_clientconfig = getLogger(f"{LOG_PREFIX}.clientconfig")
logger_mfa = getLogger(f"{LOG_PREFIX}.mfa") #MFA debug and errors. Audit events go to logger_audit
setLoggerClass(Logger)

# Audit log: debug settings changes, MFA events. Not in LOGGERS, so the debug settings can never lower it:
# always written at INFO and above. Never log a code, a secret or a password
logger_audit = getLogger(f"{LOG_PREFIX}.audit")
logger_audit.setLevel(INFO)

# SOGo loggers by the short name used in the debug settings
LOGGERS: dict[str, Logger] = {"general": logger}
LOGGERS.update({log.name.removeprefix(f"{LOG_PREFIX}."): log for log in (
    logger_api, logger_usersource, logger_config, logger_auth, logger_sql, logger_imap, logger_sieve,
    logger_cache, logger_mail_server, logger_mail_outgoing, logger_user_profile, logger_calendar,
    logger_agent, logger_contact, logger_ldap, logger_mfa)})


def set_logger_levels(levels: dict[str, int]) -> None:
    """
    Set the level of every SOGo logger. A logger missing from levels takes the level of the root logger

    :param levels: Short logger name (imap) -> level
    :type levels: dict[str, int]
    """
    for name, log in LOGGERS.items():
        log.setLevel(levels.get(name, NOTSET))


def set_traces(traces: dict[str, LogTrace]) -> None:
    """
    Replace the traced users of the process. Applies from the next request or job

    :param traces: uid -> trace
    :type traces: dict[str, LogTrace]
    """
    _Traces.by_uid = dict(traces)


def set_log_context(uid: str, domain: str = "") -> None:
    """
    Set the user of the current request or job: written in each record, and traced if it has a valid trace

    :param uid: uid of the user, empty if unknown
    :type uid: str
    :param domain: domain of the user, empty if unknown
    :type domain: str
    """
    _log_uid.set(uid or NO_CONTEXT)
    _log_domain.set(domain or NO_CONTEXT)
    trace = _Traces.by_uid.get(uid) if uid else None
    if trace is not None and trace.expires_at <= datetime.now(timezone.utc):
        trace = None
    _trace_levels.set(trace.levels if trace is not None else None)


def clear_log_context() -> None:
    """
    Forget the user of the current request or job. To call at its end: a worker thread serves other users next
    """
    _log_uid.set(NO_CONTEXT)
    _log_domain.set(NO_CONTEXT)
    _trace_levels.set(None)


# Protocol dumps of the libraries (imaplib, smtplib, sievelib, python-ldap), written through the SOGo loggers at DEBUG.
# Each client turns its dump on only when its logger is at DEBUG for the current request or job (level or trace),
# and off while it authenticates: the dumps hold the credentials.
PROTOCOL_LINE_MAX = 2000


def log_protocol(log: Logger, text: str | bytes) -> None:
    """
    Write a line of a protocol dump at DEBUG, cut when longer than PROTOCOL_LINE_MAX (mail bodies...)

    :param log: SOGo logger of the protocol
    :type log: Logger
    :param text: Line written by the library
    :type text: str | bytes
    """
    if not log.isEnabledFor(DEBUG):
        return
    if isinstance(text, bytes):
        text = text.decode(errors="replace")
    text = text.rstrip("\r\n")
    if len(text) > PROTOCOL_LINE_MAX:
        text = f"{text[:PROTOCOL_LINE_MAX]}... ({len(text)} chars)"
    log.debug("%s", text)


class ProtocolLogFile:
    """
    File-like object sending what a library writes (python-ldap trace_file) to a SOGo logger, see log_protocol
    """
    def __init__(self, log: Logger) -> None:
        self.log = log

    def write(self, text: str) -> int:
        """Write one block of the dump"""
        log_protocol(self.log, text)
        return len(text)

    def flush(self) -> None:
        """Nothing buffered"""
