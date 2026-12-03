"""Unit tests for CalObjectInstancesSerializerIcal - the instances of one UID, without recurrence rule."""

from datetime import datetime, timezone

from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalObjectInstancesSerializerIcal import CalObjectInstancesSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal

_UTC = timezone.utc


# ========== Tests for serialize ==========


def test_occurrences_without_recurrence_rule():
    rule = CalRecurrenceRule(
        frequency=RecurrenceFrequency.WEEKLY, additional_dates=[datetime(2026, 11, 4, 9, tzinfo=_UTC)]
    )
    occurrences = [
        CalEvent(
            uid="weekly@example.org",
            title="Weekly",
            component_type=ComponentType.EVENT,
            date_start=datetime(2026, 11, day, 9, tzinfo=_UTC),
            date_end=datetime(2026, 11, day, 10, tzinfo=_UTC),
            recurrence_id=datetime(2026, 11, day, 9, tzinfo=_UTC),
            recurrence_rule=rule,
            recurrence_exceptions=[datetime(2026, 11, 16, 9, tzinfo=_UTC)],
        )
        for day in (2, 9)
    ]
    serializer = CalObjectInstancesSerializerIcal(
        CalObjectSerializerIcal(CalEventsSerializerIcal(CalEventSerializerIcal()))
    )
    ics = serializer.serialize(occurrences)
    assert ics.count("BEGIN:VEVENT") == 2
    assert "RECURRENCE-ID:20261102T090000Z" in ics
    assert "RECURRENCE-ID:20261109T090000Z" in ics
    assert "RRULE" not in ics
    assert "RDATE" not in ics
    assert "EXDATE" not in ics
    assert occurrences[0].recurrence_rule is rule


def test_instances_in_utc():
    event = CalEvent(
        uid="paris@example.org",
        title="Paris",
        date_start=datetime(2026, 11, 2, 9, tzinfo=_UTC),
        date_end=datetime(2026, 11, 2, 10, tzinfo=_UTC),
        timezone="Europe/Paris",
    )
    serializer = CalObjectInstancesSerializerIcal(
        CalObjectSerializerIcal(CalEventsSerializerIcal(CalEventSerializerIcal()))
    )
    ics = serializer.serialize([event])
    assert "DTSTART:20261102T090000Z" in ics
    assert "TZID" not in ics
