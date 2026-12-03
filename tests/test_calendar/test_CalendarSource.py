"""
Unit tests for CalendarSource base class.

Covers: filter_date_start, filter_date_end, search (case + accent insensitive),
filter pipeline, get_all_events UTC normalization and default bounds.
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.source.CalendarSource import CalendarSource, _DEFAULT_START

_UTC = timezone.utc


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _event(uid, start, end, **kwargs):
    # As stored: every row is named after its object
    kwargs.setdefault("object_name", f"{uid}.ics")
    return CalEvent(uid=uid, title=kwargs.get("title", uid), date_start=start, date_end=end, **{
        k: v for k, v in kwargs.items() if k != "title"
    })


class FakeCalendarSource(CalendarSource):
    def __init__(self, events=None, outside=()):
        super().__init__(CalCalendar(user_uid="test", name="Test"))
        self._events = events or []
        # Rows outside the range listed, read by name of their object only
        self._outside = list(outside)
        self.fetched = []

    def _fetch_events(self, start, end, search=None, object_names=None):
        self.fetched.append(object_names)
        return list(self._events) + [
            event for event in self._outside if object_names and event.object_name in object_names
        ]


@pytest.fixture
def source():
    return FakeCalendarSource()


@pytest.fixture
def three_events():
    return [
        _event("e1", _dt(2026, 1, 1, 9), _dt(2026, 1, 1, 10), title="Morning standup"),
        _event("e2", _dt(2026, 1, 2, 14), _dt(2026, 1, 2, 15), title="Code review",
               description="Review pull request"),
        _event("e3", _dt(2026, 1, 3, 10), _dt(2026, 1, 3, 11), title="Planning",
               location="Conference room"),
    ]


# ========== filter_date_start ==========

def test_filter_date_start(source, three_events):
    # start = Jan 2 noon: e1 ended Jan 1 -> excluded
    result = source._filter_date_start(three_events, _dt(2026, 1, 2, 12))
    uids = [e.uid for e in result]
    assert "e1" not in uids
    assert "e2" in uids
    assert "e3" in uids


# ========== filter_date_end ==========

def test_filter_date_end(source, three_events):
    # end = Jan 1 noon: e2 and e3 start later -> excluded
    result = source._filter_date_end(three_events, _dt(2026, 1, 1, 12))
    uids = [e.uid for e in result]
    assert "e1" in uids
    assert "e2" not in uids
    assert "e3" not in uids


# ========== search ==========

def test_search_matches_title(source, three_events):
    assert len(source.search(three_events, "standup")) == 1


def test_search_case_insensitive(source, three_events):
    assert source.search(three_events, "STANDUP") == source.search(three_events, "standup")


def test_search_matches_description(source, three_events):
    result = source.search(three_events, "pull request")
    assert result[0].uid == "e2"


def test_search_matches_location(source, three_events):
    result = source.search(three_events, "conference")
    assert result[0].uid == "e3"


def test_search_no_match(source, three_events):
    assert source.search(three_events, "nonexistent") == []


def test_search_accent_insensitive(source):
    events = [_event("e1", _dt(2026, 1, 1), _dt(2026, 1, 1, 1), title="Réunion d'équipe")]
    assert len(source.search(events, "reunion")) == 1
    assert len(source.search(events, "equipe")) == 1


def test_search_accent_in_query(source):
    events = [_event("e1", _dt(2026, 1, 1), _dt(2026, 1, 1, 1), title="Etape finale")]
    assert len(source.search(events, "étape")) == 1


# ========== filter pipeline ==========

def test_filter_combines_date_range_and_search(source, three_events):
    result = source._filter(three_events, _dt(2026, 1, 1), _dt(2026, 1, 2, 23), "review")
    assert len(result) == 1
    assert result[0].uid == "e2"


# ========== get_all_events: UTC normalization and default bounds ==========

def test_default_start_includes_past_events():
    past = _event("past", _dt(2000, 1, 1, 9), _dt(2000, 1, 1, 10))
    source = FakeCalendarSource([past])
    events = source.get_all_events(start=None, end=_dt(2030, 1, 1))
    assert any(e.uid == "past" for e in events)


def test_default_end_excludes_far_future():
    future = _event("future", _dt(2099, 1, 1, 9), _dt(2099, 1, 1, 10))
    source = FakeCalendarSource([future])
    events = source.get_all_events(start=_DEFAULT_START, end=None)
    assert not any(e.uid == "future" for e in events)


def test_naive_datetime_treated_as_utc():
    past = _event("past", _dt(2000, 1, 1, 9), _dt(2000, 1, 1, 10))
    source = FakeCalendarSource([past])
    events = source.get_all_events(start=datetime(2000, 1, 1), end=datetime(2030, 1, 1))
    assert any(e.uid == "past" for e in events)


# ========== expand flag (export pipeline) ==========

def _recurring_master(uid):
    from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
    from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency

    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5)
    return _event(uid, _dt(2026, 1, 1, 9), _dt(2026, 1, 1, 10), recurrence_rule=rule)


def test_expand_true_explodes_recurring_master():
    master = _recurring_master("daily")
    source = FakeCalendarSource([master])
    events = source.get_all_events(start=_dt(2026, 1, 1), end=_dt(2026, 1, 31), expand=True)
    # DAILY count=5 -> five distinct occurrences, each carrying a recurrence_id.
    occurrences = [e for e in events if e.uid == "daily"]
    assert len(occurrences) == 5
    assert all(e.recurrence_id is not None for e in occurrences)


def test_expand_false_keeps_single_master_with_rrule():
    master = _recurring_master("daily")
    source = FakeCalendarSource([master])
    events = source.get_all_events(start=_dt(2026, 1, 1), end=_dt(2026, 1, 31), expand=False)
    masters = [e for e in events if e.uid == "daily"]
    assert len(masters) == 1
    assert masters[0].recurrence_rule is not None
    assert masters[0].recurrence_id is None


def test_expand_false_default_end_captures_future():
    # Without an explicit end, expand=False must reach far into the future (export semantics),
    # unlike expand=True which clamps to now.
    future = _event("future", _dt(2099, 1, 1, 9), _dt(2099, 1, 1, 10))
    source = FakeCalendarSource([future])
    assert any(e.uid == "future" for e in source.get_all_events(expand=False))
    assert not any(e.uid == "future" for e in source.get_all_events(expand=True))


def test_object_names_given_to_the_fetch():
    source = FakeCalendarSource()
    source.get_all_events(expand=False, object_names=["e.ics"])
    assert source.fetched == [["e.ics"]]


# ========== expansion of the detached occurrences ==========

def test_expand_keeps_an_occurrence_moved_into_the_range():
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, count=4)
    # As stored: the slot of a detached occurrence is in the EXDATE of its series
    master = _event(
        "weekly",
        _dt(2026, 11, 2, 9),
        _dt(2026, 11, 2, 10),
        recurrence_rule=rule,
        recurrence_exceptions=[_dt(2026, 11, 2, 9)],
    )
    # The occurrence of the first Monday is moved into the range, three weeks later
    moved = _event(
        "weekly", _dt(2026, 11, 25, 9), _dt(2026, 11, 25, 10), title="Moved", recurrence_id=_dt(2026, 11, 2, 9)
    )
    events = FakeCalendarSource([master, moved]).get_all_events(start=_dt(2026, 11, 20), end=_dt(2026, 11, 30))
    assert [(e.title, e.date_start) for e in events] == [
        ("weekly", _dt(2026, 11, 23, 9)),
        ("Moved", _dt(2026, 11, 25, 9)),
    ]


def test_expand_keeps_the_occurrences_without_master():
    # An invitation to some occurrences of a series only
    invited = _event("invited", _dt(2026, 11, 25, 9), _dt(2026, 11, 25, 10), recurrence_id=_dt(2026, 11, 25, 9))
    later = _event("invited", _dt(2026, 12, 2, 9), _dt(2026, 12, 2, 10), recurrence_id=_dt(2026, 12, 2, 9))
    events = FakeCalendarSource([invited, later]).get_all_events(start=_dt(2026, 11, 20), end=_dt(2026, 11, 30))
    assert events == [invited]


@pytest.mark.parametrize(
    "rule",
    [
        # The series shortened to its first two weeks
        CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, count=2),
        # The series made non-recurring
        None,
    ],
)
def test_expand_drops_the_occurrences_out_of_the_series(rule):
    master = _event("weekly", _dt(2026, 11, 2, 9), _dt(2026, 11, 2, 10), recurrence_rule=rule)
    moved = _event("weekly", _dt(2026, 11, 24, 9), _dt(2026, 11, 24, 10), recurrence_id=_dt(2026, 11, 23, 9))
    source = FakeCalendarSource([moved], outside=[master])
    assert not source.get_all_events(start=_dt(2026, 11, 20), end=_dt(2026, 11, 30))
    assert source.fetched == [None, ["weekly.ics"]]


def test_expand_drops_an_occurrence_of_a_slot_left_by_the_series():
    # The weekly series now happens every two weeks: the slot of the 23rd is no longer generated
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, interval=2)
    master = _event("weekly", _dt(2026, 11, 2, 9), _dt(2026, 11, 2, 10), recurrence_rule=rule)
    moved = _event("weekly", _dt(2026, 11, 24, 9), _dt(2026, 11, 24, 10), recurrence_id=_dt(2026, 11, 23, 9))
    source = FakeCalendarSource([master, moved])
    assert not source.get_all_events(start=_dt(2026, 11, 20), end=_dt(2026, 11, 30))
    assert source.fetched == [None]


def test_expand_compares_the_moved_occurrences_to_one_expansion():
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, interval=2)
    slots = [_dt(2026, 11, 2, 9), _dt(2026, 11, 9, 9), _dt(2026, 11, 16, 9)]
    master = _event(
        "weekly",
        _dt(2026, 11, 2, 9),
        _dt(2026, 11, 2, 10),
        recurrence_rule=rule,
        recurrence_exceptions=slots,
    )
    # All moved into the range: the slot of the 9th is not generated every two weeks
    moved = [_event("weekly", _dt(2026, 11, 25, 9), _dt(2026, 11, 25, 10), recurrence_id=slot) for slot in slots]
    source = FakeCalendarSource(moved, outside=[master])
    with patch.object(source._rrule_engine, "expand", wraps=source._rrule_engine.expand) as expand:
        events = source.get_all_events(start=_dt(2026, 11, 20), end=_dt(2026, 11, 30))
    assert events == [moved[0], moved[2]]
    assert expand.call_count == 1


def _moved(slot):
    return _event("serie", _dt(2026, 11, 25, 9), _dt(2026, 11, 25, 10), recurrence_id=slot)


def _listed_moved(rule, date_start, overrides):
    master = _event("serie", date_start, date_start.replace(hour=date_start.hour + 1), recurrence_rule=rule)
    source = FakeCalendarSource(overrides, outside=[master])
    return source.get_all_events(start=_dt(2026, 11, 20), end=_dt(2026, 11, 30))


def test_expand_drops_an_occurrence_of_a_slot_too_far():
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, interval=200)
    start = _dt(2026, 11, 2, 9)
    # The slot of the year 9999 must hide neither the occurrence of the first slot nor the one years after it
    kept = [_moved(start), _moved(start + timedelta(weeks=200))]
    assert _listed_moved(rule, start, [kept[0], _moved(_dt(9999, 12, 30, 9)), kept[1]]) == kept


@pytest.mark.parametrize("error", [OverflowError, ValueError])
def test_expand_failing_out_of_the_series(error):
    single = _event("single", _dt(2026, 11, 24, 9), _dt(2026, 11, 24, 10))
    master = _recurring_master("serie")
    source = FakeCalendarSource([single, _moved(_dt(2026, 1, 1, 9))], outside=[master])
    with patch.object(source._rrule_engine, "expand", side_effect=error):
        assert source.get_all_events(start=_dt(2026, 11, 20), end=_dt(2026, 11, 30)) == [single]


@pytest.mark.parametrize(
    "rule",
    [
        # The last of the days of the week, the Friday
        CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, by_day=["MO", "FR"], by_set_pos=[-1]),
        # The last of the hours of the day, 15:00
        CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, by_hour=[9, 15], by_set_pos=[-1]),
    ],
)
def test_expand_last_slot_not_the_last_of_its_period(rule):
    # Monday the 9th, 9:00
    assert not _listed_moved(rule, _dt(2026, 11, 2, 9), [_moved(_dt(2026, 11, 9, 9))])


def test_expand_last_slot_before_the_time_of_the_first_day():
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.MONTHLY, by_month_day=[1], by_hour=[8, 9])
    moved = _moved(_dt(2026, 12, 1, 8))
    assert _listed_moved(rule, _dt(2026, 11, 1, 9), [moved]) == [moved]
