# -*- coding: utf-8 -*-

"""
Defines the debug settings: level of each logger and traced users.

Stored in their own column of the settings table and read with the system settings on every request,
so a change applies to all workers at their next request, without restart (apply_debug_settings).
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Type

from marshmallow import fields, validate, ValidationError

from app.config.settings.SogoSchema import SogoSchema
from app.utils.logger.logger import LOG_LEVELS, LOGGERS, LogTrace, logger, set_logger_levels, set_traces

# Lifetime of a trace created without an expiry date
DEFAULT_TRACE_DURATION = timedelta(hours=24)

def get_all_debug_schemas() -> list[Type[SogoSchema]]:
    """
    Return a list with all Sogo Debug Schema classes

    :return: List with all debug schema classes
    :rtype: list[Type[SogoSchema]]
    """
    all_schemas: list[Type[SogoSchema]] = [DebugLogLevelSettings, DebugTraceSettings]
    return all_schemas

def level_setting_name(logger_name: str) -> str:
    """
    Return the name of the setting holding the level of a logger

    :param logger_name: Short name of the logger (key of LOGGERS)
    :type logger_name: str
    :return: Setting name, e.g. SOGO_DBG_LOG_IMAP
    :rtype: str
    """
    return f"SOGO_DBG_LOG_{logger_name.upper()}"

def _level_field() -> fields.String:
    return fields.String(load_default="WARNING", dump_default="WARNING", validate=validate.OneOf(list(LOG_LEVELS)))

def _default_expiry() -> str:
    return (datetime.now(timezone.utc) + DEFAULT_TRACE_DURATION).isoformat()

def _validate_expiry(value: str) -> None:
    """
    An expiry date must be an ISO 8601 date with a time zone
    """
    try:
        date = datetime.fromisoformat(value)
    except ValueError as e:
        raise ValidationError("Not an ISO 8601 date") from e
    if date.tzinfo is None:
        raise ValidationError("The date must have a time zone")


class DebugLogLevelSettings(SogoSchema):
    """
    Level of each logger, for all users. One setting per logger of LOGGERS
    """
    subparent = "DEBUG_LOG_LEVELS"

    SOGO_DBG_LOG_GENERAL      = _level_field()
    SOGO_DBG_LOG_API          = _level_field()
    SOGO_DBG_LOG_USERSOURCE   = _level_field()
    SOGO_DBG_LOG_CONFIG       = _level_field()
    SOGO_DBG_LOG_AUTH         = _level_field()
    SOGO_DBG_LOG_SQL          = _level_field()
    SOGO_DBG_LOG_IMAP         = _level_field()
    SOGO_DBG_LOG_SIEVE        = _level_field()
    SOGO_DBG_LOG_CACHE        = _level_field()
    SOGO_DBG_LOG_MAILSERVER   = _level_field()
    SOGO_DBG_LOG_MAILOUTGOING = _level_field()
    SOGO_DBG_LOG_USERPROFILE  = _level_field()
    SOGO_DBG_LOG_CALENDAR     = _level_field()
    SOGO_DBG_LOG_AGENT        = _level_field()
    SOGO_DBG_LOG_CONTACT      = _level_field()
    SOGO_DBG_LOG_LDAP         = _level_field()
    SOGO_DBG_LOG_MFA          = _level_field()

    case_insensitive = {level_setting_name(name) for name in LOGGERS}


class DebugTraceSettings(SogoSchema):
    """
    Trace of one user, the key is its uid: levels used for its requests and jobs only, until an expiry date.
    Debug logs can hold private data (mails, contacts...): a trace always ends.
    """
    subparent = "DEBUG_TRACES"
    is_duplicable = True
    is_uid = "SOGO_DBG_TRACE_UID"

    SOGO_DBG_TRACE_UID        = fields.String(required=True, validate=validate.Length(min=1)) #Filled with the key of the block
    SOGO_DBG_TRACE_LOGGERS    = fields.List(fields.String(validate=validate.OneOf(list(LOGGERS))),
                                            load_default=list, dump_default=list) #Loggers traced, empty for all
    SOGO_DBG_TRACE_LEVEL      = fields.String(load_default="DEBUG", dump_default="DEBUG", validate=validate.OneOf(list(LOG_LEVELS)))
    SOGO_DBG_TRACE_EXPIRES_AT = fields.String(load_default=_default_expiry, validate=_validate_expiry) #ISO 8601 with time zone,
                                                                                                       #default now + DEFAULT_TRACE_DURATION

    case_insensitive = {"SOGO_DBG_TRACE_LEVEL"}


def prepare_debug_settings(settings: dict) -> None:
    """
    Prepare the merged debug settings before their validation: the uid of a trace is its key,
    and expired traces are removed

    :param settings: Debug settings, changed in place
    :type settings: dict
    """
    traces = settings.get(DebugTraceSettings.subparent)
    if not isinstance(traces, dict):
        return
    now = datetime.now(timezone.utc)
    for uid, trace in list(traces.items()):
        if not isinstance(trace, dict):
            continue
        trace[DebugTraceSettings.is_uid] = uid
        expires_at = trace.get("SOGO_DBG_TRACE_EXPIRES_AT")
        try:
            expired = isinstance(expires_at, str) and datetime.fromisoformat(expires_at) <= now
        except (ValueError, TypeError):
            expired = False #Rejected by the validation
        if expired:
            del traces[uid]


class _AppliedDebugSettings:
    """
    Debug settings applied in this process, to only apply them again when they change
    """
    settings: dict | None = None


def apply_debug_settings(settings: dict) -> None:
    """
    Apply the debug settings to the loggers of this process if they changed since the last call.
    Called on every request: when nothing changed, it costs a comparison of two small dicts.

    :param settings: Debug settings as stored, {} if there are none
    :type settings: dict
    """
    if settings == _AppliedDebugSettings.settings:
        return

    levels_settings: dict = settings.get(DebugLogLevelSettings.subparent) or {}
    levels: dict[str, int] = {}
    for name in LOGGERS:
        level = LOG_LEVELS.get(levels_settings.get(level_setting_name(name), ""))
        if level is not None:
            levels[name] = level
    set_logger_levels(levels)

    traces: dict[str, LogTrace] = {}
    for uid, trace in (settings.get(DebugTraceSettings.subparent) or {}).items():
        try:
            expires_at = datetime.fromisoformat(trace["SOGO_DBG_TRACE_EXPIRES_AT"])
            level = LOG_LEVELS[trace.get("SOGO_DBG_TRACE_LEVEL", "DEBUG")]
        except (KeyError, TypeError, ValueError) as e:
            logger.error("Invalid debug trace for uid %s, ignored: %s", uid, repr(e))
            continue
        if expires_at.tzinfo is None:
            logger.error("Invalid debug trace for uid %s, ignored: expiry date without time zone", uid)
            continue
        names = trace.get("SOGO_DBG_TRACE_LOGGERS") or list(LOGGERS)
        traces[uid] = LogTrace(expires_at=expires_at,
                               levels={LOGGERS[name].name: level for name in names if name in LOGGERS})
    set_traces(traces)

    _AppliedDebugSettings.settings = deepcopy(settings)
