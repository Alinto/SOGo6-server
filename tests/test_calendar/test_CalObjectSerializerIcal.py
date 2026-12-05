"""Unit tests for CalObjectSerializerIcal - the VCALENDAR of one UID."""

from datetime import datetime, timezone

import pytest

from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal

_UTC = timezone.utc


def _serialize(events):
    return CalObjectSerializerIcal(CalEventsSerializerIcal(CalEventSerializerIcal())).serialize(events)


# ========== Tests for serialize ==========


def test_master_and_detached_occurrence():
    master = CalEvent(
        uid="weekly@example.org",
        title="Weekly",
        component_type=ComponentType.EVENT,
        date_start=datetime(2026, 11, 2, 9, tzinfo=_UTC),
        date_end=datetime(2026, 11, 2, 10, tzinfo=_UTC),
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY),
    )
    moved = CalEvent(
        uid="weekly@example.org",
        title="Weekly, moved",
        component_type=ComponentType.EVENT,
        date_start=datetime(2026, 11, 9, 11, tzinfo=_UTC),
        date_end=datetime(2026, 11, 9, 12, tzinfo=_UTC),
        recurrence_id=datetime(2026, 11, 9, 9, tzinfo=_UTC),
    )
    ics = _serialize([master, moved])
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 2
    assert ics.count("UID:weekly@example.org") == 2
    assert "RRULE:FREQ=WEEKLY" in ics
    assert "RECURRENCE-ID:20261109T090000Z" in ics
    assert "X-WR-CALNAME" not in ics


def test_task():
    task = CalEvent(
        uid="todo@example.org",
        title="Todo",
        component_type=ComponentType.TASK,
        date_start=datetime(2026, 11, 2, 9, tzinfo=_UTC),
    )
    ics = _serialize([task])
    assert ics.count("BEGIN:VTODO") == 1
    assert "BEGIN:VEVENT" not in ics


def test_dtstamp_is_the_last_revision_of_the_row():
    event = CalEvent(
        uid="single@example.org",
        title="Single",
        component_type=ComponentType.EVENT,
        date_start=datetime(2026, 11, 2, 9, tzinfo=_UTC),
        date_end=datetime(2026, 11, 2, 10, tzinfo=_UTC),
        updated_at=datetime(2026, 11, 20, 8, 30, tzinfo=_UTC),
    )
    ics = _serialize([event])
    assert ics.count("DTSTAMP:") == 1
    assert "DTSTAMP:20261120T083000Z" in ics
    assert _serialize([event]) == ics


def test_recurring_task_with_exception():
    master = CalEvent(
        uid="todo@example.org",
        title="Weekly report",
        component_type=ComponentType.TASK,
        date_start=datetime(2026, 11, 2, 9, tzinfo=_UTC),
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY),
    )
    moved = CalEvent(
        uid="todo@example.org",
        title="Weekly report, moved",
        component_type=ComponentType.TASK,
        date_start=datetime(2026, 11, 10, 9, tzinfo=_UTC),
        recurrence_id=datetime(2026, 11, 9, 9, tzinfo=_UTC),
    )
    ics = _serialize([master, moved])
    assert ics.count("BEGIN:VTODO") == 2
    assert ics.count("RECURRENCE-ID") == 1
    assert "RECURRENCE-ID:20261109T090000Z" in ics


@pytest.mark.parametrize("component_type, end", [(ComponentType.EVENT, "DTEND"), (ComponentType.TASK, "DUE")])
def test_timezone_of_the_event(component_type, end):
    event = CalEvent(
        uid="paris@example.org",
        title="Paris",
        component_type=component_type,
        date_start=datetime(2026, 11, 2, 9, tzinfo=_UTC),
        date_end=datetime(2026, 11, 2, 10, tzinfo=_UTC),
        timezone="Europe/Paris",
    )
    ics = _serialize([event])
    assert "DTSTART;TZID=Europe/Paris:20261102T100000" in ics
    assert f"{end};TZID=Europe/Paris:20261102T110000" in ics
    assert ics.index("BEGIN:VTIMEZONE") < ics.index("UID:paris@example.org")
    assert "TZID:Europe/Paris" in ics
    assert not [line for line in ics.splitlines() if line.startswith("RDATE") and "," in line]


def test_series_in_its_time_zone():
    # A client computes the occurrences in the time zone of the start, as the calendar module does
    series = CalEvent(
        uid="weekly@example.org",
        title="Weekly",
        date_start=datetime(2026, 11, 2, 9, tzinfo=_UTC),
        date_end=datetime(2026, 11, 2, 10, tzinfo=_UTC),
        timezone="Europe/Paris",
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY),
        recurrence_exceptions=[datetime(2027, 4, 5, 8, tzinfo=_UTC)],
    )
    ics = _serialize([series])
    assert "DTSTART;TZID=Europe/Paris:20261102T100000" in ics
    assert "TZID:Europe/Paris" in ics
    assert "EXDATE:20270405T080000Z" in ics
