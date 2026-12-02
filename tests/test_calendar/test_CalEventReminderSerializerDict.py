"""Unit tests for CalEventReminderSerializerDict."""

from datetime import datetime, timezone

from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.serializer.CalEventReminderSerializerDict import CalEventReminderSerializerDict


def test_dates_with_tz():
    reminder = CalEventReminder(
        event_key="evt-key",
        title="Test",
        location=None,
        date_start=datetime(2026, 11, 26, tzinfo=timezone.utc),
        date_end=datetime(2026, 11, 27, tzinfo=timezone.utc),
        timezone="America/New_York",
        calendar_timezone="Europe/Paris",
        method=ReminderMethod.POPUP,
        minutes_before=15,
        trigger_at=datetime(2026, 11, 25, 23, 45, tzinfo=timezone.utc),
    )
    assert CalEventReminderSerializerDict().serialize(reminder)["dates_with_tz"] == {
        "date_start_tz_event": "2026-11-25T19:00:00-05:00",
        "date_end_tz_event": "2026-11-26T19:00:00-05:00",
        "trigger_at_tz_event": "2026-11-25T18:45:00-05:00",
        "date_start_tz_calendar": "2026-11-26T01:00:00+01:00",
        "date_end_tz_calendar": "2026-11-27T01:00:00+01:00",
        "trigger_at_tz_calendar": "2026-11-26T00:45:00+01:00",
    }
