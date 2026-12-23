"""
Tests of the SOGo loggers: runtime levels, user context in the records and per-user traces
"""
from datetime import datetime, timedelta, timezone
from logging import DEBUG, INFO, WARNING, Handler, LogRecord, getLogger

import pytest

from app.config.settings.DebugSettings import (LEVELS_EXPIRES_AT, _AppliedDebugSettings, apply_debug_settings,
                                               describe_debug_change, get_all_debug_schemas, level_setting_name,
                                               DebugLogLevelSettings)
from app.utils.logger.logger import (LOGGERS, NO_CONTEXT, LogTrace, SogoLogger, clear_log_context, logger_imap,
                                     logger_audit, logger_sql, set_log_context, set_logger_levels, set_traces)

IN_A_DAY = datetime.now(timezone.utc) + timedelta(days=1)


class _ListHandler(Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[LogRecord] = []

    def emit(self, record: LogRecord) -> None:
        self.records.append(record)


@pytest.fixture(autouse=True)
def reset_loggers():
    """Leave the loggers as the other tests expect them"""
    yield
    set_logger_levels({})
    set_traces({})
    clear_log_context()
    _AppliedDebugSettings.settings = None
    _AppliedDebugSettings.levels_expire_at = None


def test_sogo_loggers_have_sogo_class_others_not():
    assert all(isinstance(log, SogoLogger) for log in LOGGERS.values())
    assert not isinstance(getLogger("some.library"), SogoLogger)


def test_every_logger_has_a_level_setting():
    fields = set(DebugLogLevelSettings().fields)
    assert {level_setting_name(name) for name in LOGGERS} | {LEVELS_EXPIRES_AT} == fields


def test_default_level_is_warning():
    assert not logger_sql.isEnabledFor(INFO)
    assert logger_sql.isEnabledFor(WARNING)


def test_set_logger_levels():
    set_logger_levels({"sql": DEBUG})
    assert logger_sql.isEnabledFor(DEBUG)
    assert not logger_imap.isEnabledFor(INFO)
    set_logger_levels({})
    assert not logger_sql.isEnabledFor(INFO)


def test_trace_only_for_the_traced_user():
    set_traces({"jdoe": LogTrace(expires_at=IN_A_DAY, levels={logger_imap.name: DEBUG})})

    set_log_context("asmith", "example.com")
    assert not logger_imap.isEnabledFor(DEBUG)

    set_log_context("jdoe", "example.com")
    assert logger_imap.isEnabledFor(DEBUG)
    assert not logger_sql.isEnabledFor(DEBUG)

    clear_log_context()
    assert not logger_imap.isEnabledFor(DEBUG)


def test_expired_trace_is_ignored():
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    set_traces({"jdoe": LogTrace(expires_at=past, levels={logger_imap.name: DEBUG})})
    set_log_context("jdoe")
    assert not logger_imap.isEnabledFor(DEBUG)


def test_records_carry_uid_and_domain():
    handler = _ListHandler()
    logger_sql.addHandler(handler)
    try:
        set_log_context("jdoe", "example.com")
        logger_sql.warning("with user")
        clear_log_context()
        logger_sql.warning("without user")
    finally:
        logger_sql.removeHandler(handler)

    assert (handler.records[0].uid, handler.records[0].domain) == ("jdoe", "example.com")
    assert (handler.records[1].uid, handler.records[1].domain) == (NO_CONTEXT, NO_CONTEXT)


def test_apply_debug_settings_levels_and_traces():
    apply_debug_settings({
        "DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "INFO", LEVELS_EXPIRES_AT: IN_A_DAY.isoformat()},
        "DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_LOGGERS": ["imap"], "SOGO_DBG_TRACE_LEVEL": "DEBUG",
                                  "SOGO_DBG_TRACE_EXPIRES_AT": IN_A_DAY.isoformat()}},
    })
    assert logger_sql.isEnabledFor(INFO)

    set_log_context("jdoe")
    assert logger_imap.isEnabledFor(DEBUG)
    assert not logger_sql.isEnabledFor(DEBUG)


def test_apply_debug_settings_trace_without_loggers_traces_all():
    apply_debug_settings({"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_EXPIRES_AT": IN_A_DAY.isoformat()}}})
    set_log_context("jdoe")
    assert all(log.isEnabledFor(DEBUG) for log in LOGGERS.values())


def test_apply_debug_settings_skips_invalid_trace():
    apply_debug_settings({"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_EXPIRES_AT": "2999-01-01T00:00:00"},
                                           "asmith": {}}})
    set_log_context("jdoe")
    assert not logger_imap.isEnabledFor(DEBUG)


def test_apply_debug_settings_only_when_changed():
    settings = {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG", LEVELS_EXPIRES_AT: IN_A_DAY.isoformat()}}
    apply_debug_settings(settings)
    #Changed by hand: not applied again while the settings are the same
    set_logger_levels({})
    apply_debug_settings({"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG", LEVELS_EXPIRES_AT: IN_A_DAY.isoformat()}})
    assert not logger_sql.isEnabledFor(DEBUG)

    apply_debug_settings({})
    assert not logger_sql.isEnabledFor(INFO)


def test_debug_schemas_load_defaults():
    levels_schema, trace_schema = (schema() for schema in get_all_debug_schemas())
    assert set(levels_schema.load({}).values()) == {"WARNING"}
    trace = trace_schema.load({"SOGO_DBG_TRACE_UID": "jdoe"})
    expires_at = datetime.fromisoformat(trace["SOGO_DBG_TRACE_EXPIRES_AT"])
    assert timedelta(hours=23) < expires_at - datetime.now(timezone.utc) <= timedelta(hours=24)


class _Later(datetime):
    """datetime whose now() is two days ahead"""
    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + timedelta(days=2)


def test_apply_debug_settings_levels_without_expiry_stay_at_warning():
    apply_debug_settings({"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG", "SOGO_DBG_LOG_IMAP": "ERROR"}})
    assert not logger_sql.isEnabledFor(INFO)
    assert logger_sql.isEnabledFor(WARNING)
    assert not logger_imap.isEnabledFor(WARNING) #ERROR is above WARNING: no expiry needed


def test_apply_debug_settings_levels_end_without_settings_change(monkeypatch):
    settings = {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG", LEVELS_EXPIRES_AT: IN_A_DAY.isoformat()}}
    apply_debug_settings(settings)
    assert logger_sql.isEnabledFor(DEBUG)

    monkeypatch.setattr("app.config.settings.DebugSettings.datetime", _Later)
    apply_debug_settings(settings)
    assert not logger_sql.isEnabledFor(INFO)
    assert _AppliedDebugSettings.levels_expire_at is None


def test_audit_logger_not_lowered_by_debug_settings():
    apply_debug_settings({"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_GENERAL": "CRITICAL", "SOGO_DBG_LOG_MFA": "CRITICAL"}})
    assert "audit" not in LOGGERS
    assert logger_audit.isEnabledFor(INFO)


def test_describe_debug_change():
    values = {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG", "SOGO_DBG_LOG_IMAP": "WARNING",
                                   LEVELS_EXPIRES_AT: "2030-01-01T00:00:00+00:00"},
              "DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_REASON": "ticket 42"}}}
    patch = {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "debug"}, "DEBUG_TRACES": {"jdoe": {}, "asmith": None}}
    assert describe_debug_change(patch, values) == {
        "DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG", LEVELS_EXPIRES_AT: "2030-01-01T00:00:00+00:00"},
        "DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_REASON": "ticket 42"}, "asmith": None},
    }
