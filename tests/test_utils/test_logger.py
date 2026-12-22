"""
Tests of the SOGo loggers: runtime levels, user context in the records and per-user traces
"""
from datetime import datetime, timedelta, timezone
from logging import DEBUG, INFO, WARNING, Handler, LogRecord, getLogger

import pytest

from app.config.settings.DebugSettings import (_AppliedDebugSettings, apply_debug_settings,
                                               get_all_debug_schemas, level_setting_name, DebugLogLevelSettings)
from app.utils.logger.logger import (LOGGERS, NO_CONTEXT, LogTrace, SogoLogger, clear_log_context, logger_imap,
                                     logger_sql, set_log_context, set_logger_levels, set_traces)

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


def test_sogo_loggers_have_sogo_class_others_not():
    assert all(isinstance(log, SogoLogger) for log in LOGGERS.values())
    assert not isinstance(getLogger("some.library"), SogoLogger)


def test_every_logger_has_a_level_setting():
    fields = set(DebugLogLevelSettings().fields)
    assert {level_setting_name(name) for name in LOGGERS} == fields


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
        "DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "INFO"},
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
    settings = {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG"}}
    apply_debug_settings(settings)
    #Changed by hand: not applied again while the settings are the same
    set_logger_levels({})
    apply_debug_settings({"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG"}})
    assert not logger_sql.isEnabledFor(DEBUG)

    apply_debug_settings({})
    assert not logger_sql.isEnabledFor(INFO)


def test_debug_schemas_load_defaults():
    levels_schema, trace_schema = (schema() for schema in get_all_debug_schemas())
    assert set(levels_schema.load({}).values()) == {"WARNING"}
    trace = trace_schema.load({"SOGO_DBG_TRACE_UID": "jdoe"})
    expires_at = datetime.fromisoformat(trace["SOGO_DBG_TRACE_EXPIRES_AT"])
    assert timedelta(hours=23) < expires_at - datetime.now(timezone.utc) <= timedelta(hours=24)
