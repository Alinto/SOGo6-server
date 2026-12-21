"""Unit tests for RepositoryReminder."""
from datetime import datetime, timedelta, timezone

import pytest

from app.config.db import tables as tbl
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.repository.RepositoryReminder import RepositoryReminder
from app.utils.db.Condition import (AndCondition, EqualCondition, GreaterOrEqualCondition, IsNullCondition,
                                    LessOrEqualCondition, OrCondition)

_UTC = timezone.utc


def _dt(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=_UTC)


class FakeDB:
    """Minimal fake ClientSQL for RepositoryReminder tests."""

    def __init__(self):
        self.inserted_rows = []
        self.updated_rows = []
        self.deleted_conditions = []
        self.join_result = []

    def insert_in_table(self, table_name, column_tuple, values_tuple):
        self.inserted_rows.append({"table": table_name, "cols": column_tuple, "vals": values_tuple})
        return 1

    def update_in_table(self, table_name, column_tuple, values_list, condition):
        self.updated_rows.append({"table": table_name, "cols": column_tuple, "vals": values_list, "cond": condition})
        return 1

    def delete_row_in_table(self, table_name, condition, expected_row=0):
        self.deleted_conditions.append({"table": table_name, "cond": condition})
        return 1

    def select_from_several_table(self, table, joins, columns_dict, condition, sort_by=None, order=None, limit=0):
        return iter(self.join_result)


def _make_event(**kwargs):
    defaults = dict(
        uid="evt@example.com",
        title="Test",
        date_start=_dt(2026, 6, 1, 10, 0),
        date_end=_dt(2026, 6, 1, 11, 0),
        key="evt-key-1",
        calendar_key="cal-key-1",
        reminders=[
            CalReminder(method=ReminderMethod.POPUP, minutes_before=15),
        ],
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


def _build_join_row(event_key, method, minutes_before, trigger_at, date_start, date_end, is_recurring,
                    user_uid="user@example.com"):
    """Build a row tuple matching the _FIND_COLS order from find_pending JOIN."""
    return (event_key, method, minutes_before, trigger_at, date_start, date_end, is_recurring, user_uid)


# ========== upsert_for_event ==========

def test_upsert_inserts_reminder_rows():
    db = FakeDB()
    repo = RepositoryReminder(db)
    event = _make_event()
    repo.upsert(event)
    assert len(db.inserted_rows) == 1
    vals = db.inserted_rows[0]["vals"][0]
    assert vals[0] == "evt-key-1"
    assert vals[1] == "popup"
    assert vals[2] == 15


def test_upsert_computes_trigger_at():
    db = FakeDB()
    repo = RepositoryReminder(db)
    event = _make_event()
    repo.upsert(event)
    trigger_at = db.inserted_rows[0]["vals"][0][3]
    expected = _dt(2026, 6, 1, 9, 45)
    assert trigger_at == expected


def test_upsert_sets_is_deleted_false():
    db = FakeDB()
    repo = RepositoryReminder(db)
    event = _make_event()
    repo.upsert(event)
    is_deleted = db.inserted_rows[0]["vals"][0][4]
    assert is_deleted is False


def test_upsert_soft_deletes_before_insert():
    db = FakeDB()
    repo = RepositoryReminder(db)
    event = _make_event()
    repo.upsert(event)
    assert len(db.updated_rows) == 1
    assert db.updated_rows[0]["vals"][0] is True
    assert db.updated_rows[0]["vals"][1] is not None


def test_upsert_multiple_reminders():
    db = FakeDB()
    repo = RepositoryReminder(db)
    event = _make_event(reminders=[
        CalReminder(method=ReminderMethod.POPUP, minutes_before=15),
        CalReminder(method=ReminderMethod.EMAIL, minutes_before=60),
    ])
    repo.upsert(event)
    assert len(db.inserted_rows) == 2


def test_upsert_skips_an_alarm_that_never_fires():
    db = FakeDB()
    repo = RepositoryReminder(db)
    event = _make_event(reminders=[
        CalReminder(method=ReminderMethod.NONE, minutes_before=0),
        CalReminder(method=ReminderMethod.POPUP, minutes_before=15),
    ])
    repo.upsert(event)
    assert [row["vals"][0][1] for row in db.inserted_rows] == ["popup"]


def test_upsert_no_reminders_only_deletes():
    db = FakeDB()
    repo = RepositoryReminder(db)
    event = _make_event(reminders=[])
    repo.upsert(event)
    assert len(db.updated_rows) == 1
    assert len(db.inserted_rows) == 0


def test_upsert_no_date_start_only_deletes():
    db = FakeDB()
    repo = RepositoryReminder(db)
    event = _make_event(date_start=None)
    repo.upsert(event)
    assert len(db.updated_rows) == 1
    assert len(db.inserted_rows) == 0


# ========== delete_for_event ==========

def test_delete_soft_deletes():
    db = FakeDB()
    repo = RepositoryReminder(db)
    repo.delete("evt-key-1")
    assert len(db.updated_rows) == 1
    assert db.updated_rows[0]["vals"][0] is True
    assert db.updated_rows[0]["vals"][1] is not None


# ========== purge_deleted ==========

def test_purge_deleted_all():
    db = FakeDB()
    repo = RepositoryReminder(db)
    repo.purge_deleted()
    assert len(db.deleted_conditions) == 1


def test_purge_deleted_by_event_key():
    db = FakeDB()
    repo = RepositoryReminder(db)
    repo.purge_deleted(event_key="evt-key-1")
    assert len(db.deleted_conditions) == 1


# ========== find_pending ==========

def test_find_pending_returns_models():
    db = FakeDB()
    trigger = _dt(2026, 6, 1, 9, 45)
    db.join_result = [
        _build_join_row("evt-key-1", "popup", 15, trigger,
                        _dt(2026, 6, 1, 10), _dt(2026, 6, 1, 11), False),
    ]
    repo = RepositoryReminder(db)
    results = repo.find_pending(_dt(2026, 6, 1, 9, 40), _dt(2026, 6, 1, 9, 50))
    assert len(results) == 1
    assert isinstance(results[0], CalEventReminder)
    assert results[0].event_key == "evt-key-1"
    assert results[0].method == ReminderMethod.POPUP
    assert results[0].minutes_before == 15
    assert results[0].trigger_at == trigger
    assert results[0].date_start == _dt(2026, 6, 1, 10)
    assert results[0].date_end == _dt(2026, 6, 1, 11)
    assert results[0].title is None
    assert results[0].location is None


def test_find_pending_empty():
    db = FakeDB()
    db.join_result = []
    repo = RepositoryReminder(db)
    results = repo.find_pending(_dt(2026, 6, 1), _dt(2026, 6, 2))
    assert results == []


# ========== find_pending, condition evaluated ==========

def _holds(condition, row):
    """Evaluate a condition on a row of qualified column names, as the database would."""
    if isinstance(condition, AndCondition):
        return all(_holds(part, row) for part in condition.conditions)
    if isinstance(condition, OrCondition):
        return any(_holds(part, row) for part in condition.conditions)
    if isinstance(condition, IsNullCondition):
        return row[condition.param_name] is None
    value = row[condition.param_name]
    if isinstance(condition, EqualCondition):
        return value == condition.param_value
    if value is None:
        return False
    if isinstance(condition, LessOrEqualCondition):
        return value <= condition.param_value
    assert isinstance(condition, GreaterOrEqualCondition)
    return value >= condition.param_value


class FilteringDB(FakeDB):
    """Fake whose JOIN keeps the rows the condition of the query holds for."""

    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def select_from_several_table(self, table, joins, columns_dict, condition, sort_by=None, order=None, limit=0):
        return iter([
            _build_join_row(f"key-{index}", "popup", 15, row["trigger"], row["trigger"], row["trigger"],
                            row["recurring"])
            for index, row in enumerate(self.rows)
            if _holds(condition, {
                f"{tbl.TABLE_REMINDER.name}.{tbl.COL_REM_TRIGGER_AT.name}": row["trigger"],
                f"{tbl.TABLE_REMINDER.name}.{tbl.COL_REM_IS_DELETED.name}": False,
                f"{tbl.TABLE_EVENT.name}.{tbl.COL_EVT_IS_DELETED.name}": False,
                f"{tbl.TABLE_EVENT.name}.{tbl.COL_EVT_IS_RECURRING.name}": row["recurring"],
                f"{tbl.TABLE_EVENT.name}.{tbl.COL_EVT_DATE_END_RECUR.name}": row["series_end"],
            })
        ])


def test_find_pending_keeps_a_running_series():
    # Its first occurrence reminded 60 days ago, the series runs on: its reminder is read, the expansion finds the
    # occurrence of now
    now = _dt(2026, 8, 1, 9)
    rows = [
        {"trigger": now - timedelta(days=60), "recurring": True, "series_end": None},
        {"trigger": now - timedelta(days=60), "recurring": True, "series_end": now + timedelta(days=30)},
        {"trigger": now - timedelta(days=60), "recurring": True, "series_end": now - timedelta(days=50)},
        {"trigger": now - timedelta(days=60), "recurring": False, "series_end": None},
        {"trigger": now + timedelta(days=1), "recurring": True, "series_end": None},
    ]
    results = RepositoryReminder(FilteringDB(rows)).find_pending(now - timedelta(days=45), now)
    assert [reminder.event_key for reminder in results] == ["key-0", "key-1"]


class RecordingDB(FakeDB):
    """Fake keeping the condition of each query."""

    def __init__(self):
        super().__init__()
        self.conditions = []

    def select_from_several_table(self, table, joins, columns_dict, condition, sort_by=None, order=None, limit=0):
        self.conditions.append(condition)
        return iter([])


def _conjuncts(condition):
    if isinstance(condition, AndCondition):
        return [part for sub in condition.conditions for part in _conjuncts(sub)]
    return [condition]


def test_find_pending_queries_bounded():
    # Each query is bounded by an indexed condition, the window or the running series: one condition joining both
    # would read every past reminder
    db = RecordingDB()
    RepositoryReminder(db).find_pending(_dt(2026, 6, 1), _dt(2026, 7, 1))
    trigger = f"{tbl.TABLE_REMINDER.name}.{tbl.COL_REM_TRIGGER_AT.name}"
    recurring = f"{tbl.TABLE_EVENT.name}.{tbl.COL_EVT_IS_RECURRING.name}"
    assert db.conditions
    for condition in db.conditions:
        parts = _conjuncts(condition)
        assert any(isinstance(part, GreaterOrEqualCondition) and part.param_name == trigger for part in parts) or any(
            isinstance(part, EqualCondition) and part.param_name == recurring and part.param_value is True
            for part in parts
        )


def test_find_pending_series_once_in_order():
    # A series reminded in the window is read once, the series reminded before it come first
    now = _dt(2026, 8, 1, 9)
    rows = [
        {"trigger": now - timedelta(hours=1), "recurring": True, "series_end": None},
        {"trigger": now - timedelta(minutes=30), "recurring": False, "series_end": None},
        {"trigger": now - timedelta(days=60), "recurring": True, "series_end": None},
    ]
    results = RepositoryReminder(FilteringDB(rows)).find_pending(now - timedelta(days=45), now)
    assert [reminder.event_key for reminder in results] == ["key-2", "key-0", "key-1"]
