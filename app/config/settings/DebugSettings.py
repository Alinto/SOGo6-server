# -*- coding: utf-8 -*-

"""
Defines the debug settings: level of each logger and traced users.

Stored in their own column of the settings table and read with the system settings on every request,
so a change applies to all workers at their next request, without restart (apply_debug_settings).

Debug logs can hold private data (mails, contacts, SQL rows...): levels below WARNING and traces always end,
at most SOGO_P_DEBUG_MAX_HOURS after they are set.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from logging import WARNING
from typing import Any, Type

from marshmallow import fields, validate, ValidationError

from app.config.settings.ProcessSetting import process_config
from app.config.settings.SogoSchema import SogoSchema
from app.utils.logger.logger import LOG_LEVELS, LOGGERS, LogTrace, logger, set_logger_levels, set_traces

# Lifetime of debug levels or of a trace set without an expiry date (capped by SOGO_P_DEBUG_MAX_HOURS)
DEFAULT_DEBUG_DURATION = timedelta(hours=24)

LEVELS_EXPIRES_AT = "SOGO_DBG_LOG_EXPIRES_AT"
TRACE_EXPIRES_AT = "SOGO_DBG_TRACE_EXPIRES_AT"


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

def _max_duration() -> timedelta:
    return timedelta(hours=process_config.SOGO_P_DEBUG_MAX_HOURS)

def _default_expiry() -> str:
    return (datetime.now(timezone.utc) + min(DEFAULT_DEBUG_DURATION, _max_duration())).isoformat()

def parse_expiry(value: Any) -> datetime | None:
    """
    Read a stored expiry date

    :param value: ISO 8601 date with a time zone
    :type value: Any
    :return: The date, None if missing or invalid
    :rtype: datetime | None
    """
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value)
    except ValueError:
        return None
    return date if date.tzinfo is not None else None

def _validate_expiry(value: str) -> None:
    """
    An expiry date is an ISO 8601 date with a time zone, in the future, at most SOGO_P_DEBUG_MAX_HOURS ahead
    """
    try:
        date = datetime.fromisoformat(value)
    except ValueError as e:
        raise ValidationError("Not an ISO 8601 date") from e
    if date.tzinfo is None:
        raise ValidationError("The date must have a time zone")
    now = datetime.now(timezone.utc)
    if date <= now:
        raise ValidationError("The date is in the past")
    if date > now + _max_duration():
        raise ValidationError(f"The date is more than {process_config.SOGO_P_DEBUG_MAX_HOURS} hours ahead "
                              "(SOGO_P_DEBUG_MAX_HOURS)")

def _below_warning(value: Any) -> bool:
    level = LOG_LEVELS.get(str(value).upper())
    return level is not None and level < WARNING

def _level_field() -> fields.String:
    return fields.String(load_default="WARNING", dump_default="WARNING", validate=validate.OneOf(list(LOG_LEVELS)))


class DebugLogLevelSettings(SogoSchema):
    """
    Level of each logger, for all users. One setting per logger of LOGGERS.
    Levels below WARNING last until SOGO_DBG_LOG_EXPIRES_AT, then are back to WARNING.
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
    SOGO_DBG_LOG_EXPIRES_AT   = fields.String(validate=_validate_expiry) #ISO 8601 with time zone. Set by
                                                                         #prepare_debug_settings when a level changes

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
                                                                                                       #default now + 24 h
    SOGO_DBG_TRACE_REASON     = fields.String(load_default="", dump_default="", validate=validate.Length(max=500)) #Why the
                                                                                                       #user is traced, for the audit

    case_insensitive = {"SOGO_DBG_TRACE_LEVEL"}


def _prepare_levels(levels: dict, patch_levels: dict, now: datetime) -> None:
    """
    A change of level without an expiry date starts a new default period. Ended levels below WARNING are
    set back to WARNING. The expiry date is only kept while a level is below WARNING
    """
    names = [level_setting_name(name) for name in LOGGERS]
    if patch_levels.get(LEVELS_EXPIRES_AT) is not None:
        pass #Given by the admin: checked by the validation
    elif any(name in patch_levels for name in names):
        levels[LEVELS_EXPIRES_AT] = _default_expiry()
    else:
        expiry = parse_expiry(levels.get(LEVELS_EXPIRES_AT))
        if expiry is None or expiry <= now:
            for name in names:
                if _below_warning(levels.get(name)):
                    levels[name] = "WARNING"
        elif expiry > now + _max_duration():
            #SOGO_P_DEBUG_MAX_HOURS was lowered since
            levels[LEVELS_EXPIRES_AT] = (now + _max_duration()).isoformat()
    if not any(_below_warning(levels.get(name)) for name in names):
        levels.pop(LEVELS_EXPIRES_AT, None)


def _prepare_traces(traces: dict, patch_traces: dict, now: datetime) -> None:
    """
    The uid of a trace is its key. Ended traces are removed, the others are capped to SOGO_P_DEBUG_MAX_HOURS
    """
    for uid, trace in list(traces.items()):
        if not isinstance(trace, dict):
            continue
        trace[DebugTraceSettings.is_uid] = uid
        patch_trace = patch_traces.get(uid)
        if isinstance(patch_trace, dict) and patch_trace.get(TRACE_EXPIRES_AT) is not None:
            continue #Given by the admin: checked by the validation
        expiry = parse_expiry(trace.get(TRACE_EXPIRES_AT))
        if expiry is None:
            continue #New trace (default date) or invalid date (rejected by the validation)
        if expiry <= now:
            del traces[uid]
        elif expiry > now + _max_duration():
            trace[TRACE_EXPIRES_AT] = (now + _max_duration()).isoformat()


def prepare_debug_settings(settings: dict, patch: dict) -> None:
    """
    Prepare the merged debug settings before their validation, or before showing them (empty patch):
    the uid of a trace is its key, ended levels and traces are removed, a level changed without
    expiry date gets the default one

    :param settings: Debug settings with the patch merged in, changed in place
    :type settings: dict
    :param patch: The JSON merge patch sent by the admin, {} if none
    :type patch: dict
    """
    now = datetime.now(timezone.utc)
    levels = settings.get(DebugLogLevelSettings.subparent)
    if isinstance(levels, dict):
        patch_levels = patch.get(DebugLogLevelSettings.subparent)
        _prepare_levels(levels, patch_levels if isinstance(patch_levels, dict) else {}, now)
    patch_traces = patch.get(DebugTraceSettings.subparent)
    patch_traces = patch_traces if isinstance(patch_traces, dict) else {}
    #merge_patch drops empty objects: {"jdoe": {}} (a trace with the defaults) must still create the trace
    new_uids = [uid for uid, trace in patch_traces.items() if isinstance(trace, dict)]
    if new_uids and not isinstance(settings.get(DebugTraceSettings.subparent), dict):
        settings[DebugTraceSettings.subparent] = {}
    traces = settings.get(DebugTraceSettings.subparent)
    if isinstance(traces, dict):
        for uid in new_uids:
            traces.setdefault(uid, {})
        _prepare_traces(traces, patch_traces, now)


def describe_debug_change(patch: dict, values: dict) -> dict:
    """
    What a patch changed, with the values in force after it (expiry date, reason), for the audit log

    :param patch: The JSON merge patch sent by the admin
    :type patch: dict
    :param values: Debug settings after the patch
    :type values: dict
    :return: Changed levels with the expiry date, changed traces (None when removed)
    :rtype: dict
    """
    changed: dict = {}
    patch_levels = patch.get(DebugLogLevelSettings.subparent)
    if isinstance(patch_levels, dict):
        levels = values.get(DebugLogLevelSettings.subparent) or {}
        changed[DebugLogLevelSettings.subparent] = {name: levels.get(name) for name in patch_levels}
        changed[DebugLogLevelSettings.subparent][LEVELS_EXPIRES_AT] = levels.get(LEVELS_EXPIRES_AT)
    patch_traces = patch.get(DebugTraceSettings.subparent)
    if isinstance(patch_traces, dict):
        traces = values.get(DebugTraceSettings.subparent) or {}
        changed[DebugTraceSettings.subparent] = {uid: traces.get(uid) for uid in patch_traces}
    return changed


class _AppliedDebugSettings:
    """
    Debug settings applied in this process, to only apply them again when they change or their levels end
    """
    settings: dict | None = None
    levels_expire_at: datetime | None = None #When the applied levels below WARNING end, None if there are none


def apply_debug_settings(settings: dict) -> None:
    """
    Apply the debug settings to the loggers of this process if they changed since the last call,
    or if their levels below WARNING just ended.
    Called on every request: when nothing changed, it costs a comparison of two small dicts
    (and a clock read while levels below WARNING are set).

    :param settings: Debug settings as stored, {} if there are none
    :type settings: dict
    """
    expire_at = _AppliedDebugSettings.levels_expire_at
    if settings == _AppliedDebugSettings.settings and (expire_at is None or datetime.now(timezone.utc) < expire_at):
        return

    now = datetime.now(timezone.utc)
    levels_settings: dict = settings.get(DebugLogLevelSettings.subparent) or {}
    expiry = parse_expiry(levels_settings.get(LEVELS_EXPIRES_AT))
    active = expiry is not None and now < expiry
    debug_until: datetime | None = None
    levels: dict[str, int] = {}
    for name in LOGGERS:
        level = LOG_LEVELS.get(str(levels_settings.get(level_setting_name(name), "")).upper())
        if level is None:
            continue
        if level < WARNING:
            if active:
                debug_until = expiry
            else:
                level = WARNING #Ended, or no expiry date
        levels[name] = level
    set_logger_levels(levels)

    traces: dict[str, LogTrace] = {}
    for uid, trace in (settings.get(DebugTraceSettings.subparent) or {}).items():
        try:
            expires_at = datetime.fromisoformat(trace[TRACE_EXPIRES_AT])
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
    _AppliedDebugSettings.levels_expire_at = debug_until
