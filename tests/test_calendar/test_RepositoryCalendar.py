"""Unit tests for RepositoryCalendar: preferences mapping (JSON column <-> model fields), writes of the ctag,
default calendars."""
from unittest.mock import MagicMock

from app.config.db import tables as tbl
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.repository.RepositoryCalendar import RepositoryCalendar
from app.utils.db.Condition import IsNullCondition

_COLS = tuple(col.name for col in tbl.ALL_CAL_COL)


def _row(**overrides):
    base = {name: None for name in _COLS}
    base.update(id=1, key="k", user_uid="u", is_default=False, source_type="local",
                name="Cal", timezone="UTC", ctag=0, include_in_freebusy=True)
    base.update(overrides)
    return tuple(base[name] for name in _COLS)


def _cal(**kwargs):
    return CalCalendar(key="k", user_uid="u", name="Cal", source_type=CalendarSourceType.LOCAL, **kwargs)


# ========== _row_to_calendar - unpack preferences ==========

def test_row_to_calendar_null_preferences_yields_none_defaults():
    cal = RepositoryCalendar._row_to_calendar(_row(preferences=None))
    assert cal.include_in_freebusy is True
    assert cal.default_event_duration_min is None
    assert cal.default_alarm_duration_min is None
    assert cal.default_type is None


def test_row_to_calendar_unpacks_preferences():
    prefs = {"default_event_duration_min": 45, "default_alarm_duration_min": 10, "default_type": "private"}
    cal = RepositoryCalendar._row_to_calendar(_row(preferences=prefs, include_in_freebusy=False))
    assert cal.include_in_freebusy is False
    assert cal.default_event_duration_min == 45
    assert cal.default_alarm_duration_min == 10
    assert cal.default_type == EventVisibility.PRIVATE


# ========== _pack_preferences ==========

def test_pack_preferences_all_unset_returns_none():
    assert RepositoryCalendar._pack_preferences(_cal()) is None


def test_pack_preferences_groups_set_fields_and_stores_enum_value():
    cal = _cal(default_event_duration_min=60, default_alarm_duration_min=5, default_type=EventVisibility.CONFIDENTIAL)
    assert RepositoryCalendar._pack_preferences(cal) == {
        "default_event_duration_min": 60,
        "default_alarm_duration_min": 5,
        "default_type": "confidential",
    }


def test_pack_then_unpack_round_trip():
    cal = _cal(default_event_duration_min=30, default_type=EventVisibility.PUBLIC)
    packed = RepositoryCalendar._pack_preferences(cal)
    restored = RepositoryCalendar._row_to_calendar(_row(preferences=packed))
    assert restored.default_event_duration_min == 30
    assert restored.default_alarm_duration_min is None
    assert restored.default_type == EventVisibility.PUBLIC


def test_pack_then_unpack_display_order():
    packed = RepositoryCalendar._pack_preferences(_cal(display_order=2))
    assert packed == {"display_order": 2}
    assert RepositoryCalendar._row_to_calendar(_row(preferences=packed)).display_order == 2


# ========== increment_ctag and update ==========


class FakeDb:
    def __init__(self, ctags, updated=0):
        self.ctags = ctags
        self.updated = updated
        self.updates = []

    def select_from_table(self, table, columns, condition, limit=0):
        return iter([(self.ctags[condition.param_value],)] if condition.param_value in self.ctags else [])

    def update_in_table(self, table_name, column_tuple, values_list, condition):
        self.updates.append((column_tuple, values_list, condition))
        return self.updated


def test_increment_ctag_on_condition_of_the_value_read():
    db = FakeDb({"k": 4})
    RepositoryCalendar(db).increment_ctag("k")
    [(columns, values, condition)] = db.updates
    assert columns == ("ctag", "updated_at")
    assert values[0] == 5
    assert repr(condition) == "AndCondition(EqualCondition(key == 'k') AND EqualCondition(ctag == 4))"


def test_increment_ctag_never_set():
    db = FakeDb({"k": None})
    RepositoryCalendar(db).increment_ctag("k")
    [(_, values, condition)] = db.updates
    assert values[0] == 1
    assert isinstance(condition.conditions[1], IsNullCondition)


def test_increment_ctag_of_an_unknown_calendar():
    db = FakeDb({})
    RepositoryCalendar(db).increment_ctag("k")
    assert not db.updates


def test_update_leaves_the_ctag():
    db = FakeDb({}, updated=1)
    RepositoryCalendar(db).update(_cal(id=1, ctag=0))
    [(columns, _, _)] = db.updates
    assert "ctag" not in columns


# ========== find_default_calendars ==========

def test_find_default_calendars_one_query_per_chunk():
    db = MagicMock()
    db.select_from_table.side_effect = [
        [_row(key="ka", user_uid="room-a", is_default=True), _row(key="kb", user_uid="room-b", is_default=True)],
        [],
    ]
    found = RepositoryCalendar(db).find_default_calendars(["room-a", "room-b", "room-c"], chunk=2)
    assert {uid: cal.key for uid, cal in found.items()} == {"room-a": "ka", "room-b": "kb"}
    assert db.select_from_table.call_count == 2
