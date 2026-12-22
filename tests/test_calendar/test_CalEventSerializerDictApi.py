from datetime import datetime, timezone

from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.serializer.CalEventSerializerDictApi import CalEventSerializerDictApi


def test_reminder_never_shown_not_served():
    """Apple Calendar writes an alarm never shown (ACTION:NONE, at 1976) to have none: it is no reminder."""
    never = CalReminder(method=ReminderMethod.NONE, minutes_before=26680744)
    event = CalEvent(
        uid="u@e.com",
        title="T",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 1, 1, tzinfo=timezone.utc),
        reminders=[never, CalReminder(method=ReminderMethod.POPUP, minutes_before=15)],
    )
    assert CalEventSerializerDictApi().serialize(event)["reminders"] == [{"method": "popup", "minutes_before": 15}]
    assert event.reminders[0] is never
