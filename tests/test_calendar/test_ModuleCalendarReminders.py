"""Unit tests for ModuleCalendar.get_reminders: the events of the reminders read."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod

_NOW = datetime.now(timezone.utc)


def _reminder(event_key):
    return CalEventReminder(
        event_key=event_key, title=None, location=None, date_start=_NOW, date_end=_NOW + timedelta(hours=1),
        timezone=None, calendar_timezone=None, method=ReminderMethod.EMAIL, minutes_before=15,
        trigger_at=_NOW - timedelta(minutes=15), user_uid="alice@example.com",
    )


def test_calendars_of_an_owner_read_once_for_all_its_reminders():
    """Each reminder of a series is read at each sweep: the calendars of its owner are read once, and the events of its
    reminders in one query by calendar, not one by reminder."""
    events = {
        key: CalEvent(uid=key, title=key, key=key, date_start=_NOW, date_end=_NOW + timedelta(hours=1))
        for key in ("k1", "k2", "k3")
    }
    source = MagicMock()
    source.get_events_by_keys.side_effect = lambda keys: [events[key] for key in keys]
    module = object.__new__(ModuleCalendar)
    module._db = MagicMock()
    module._sources = MagicMock()
    module._sources.get_all_owned.return_value = [source]
    with patch("app.module.calendar.reminder.ReminderProcessor.RepositoryReminder") as repository:
        repository.return_value.find_pending.return_value = [_reminder(key) for key in events]
        reminders = module.get_reminders(None, method=ReminderMethod.EMAIL)
    module._sources.get_all_owned.assert_called_once_with("alice@example.com")
    source.get_events_by_keys.assert_called_once()
    assert sorted(reminder.event_key for reminder in reminders) == ["k1", "k2", "k3"]
