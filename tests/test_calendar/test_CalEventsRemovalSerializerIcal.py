from datetime import datetime, timezone

from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.serializer.CalEventsRemovalSerializerIcal import CalEventsRemovalSerializerIcal


def test_removal_without_status():
    """The CANCEL of the attendees taken off a component lists them without STATUS (RFC 5546 section 3.2.5)."""
    event = CalEvent(
        uid="u@example.com",
        title="Meeting",
        date_start=datetime(2026, 6, 1, 9, tzinfo=timezone.utc),
        date_end=datetime(2026, 6, 1, 10, tzinfo=timezone.utc),
        status=EventStatus.CONFIRMED,
        organizer=CalOrganizer(email="alice@example.com"),
        attendees=[CalAttendee(email="carol@example.com")],
    )
    ical = CalEventsRemovalSerializerIcal().serialize([event]).replace("\r\n ", "")
    assert "METHOD:CANCEL" in ical and "mailto:carol@example.com" in ical
    assert "STATUS:" not in ical
