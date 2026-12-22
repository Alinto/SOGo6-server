"""Unit tests for CalObjectDeserializerIcalApple."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from app.auth.User import User
from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.module.calendar.serializer.CalObjectDeserializerIcalApple import CalObjectDeserializerIcalApple

_START = datetime(2026, 11, 3, 9, tzinfo=timezone.utc)

# The copy of an invitation of boss, stored for me
STORED = CalEvent(
    key="k-invitation",
    uid="invitation@example.org",
    title="Meeting",
    component_type=ComponentType.EVENT,
    date_start=_START,
    date_end=_START + timedelta(hours=1),
    organizer=CalOrganizer(email="boss@example.com"),
    attendees=[CalAttendee(email="me@example.com", rsvp=True), CalAttendee(email="other@example.com", rsvp=True)],
)

# The copy as Apple Calendar writes it back once me accepts it
ANSWERED = "\r\n".join([
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Apple Inc.//macOS 27.2//EN",
    "BEGIN:VEVENT",
    "UID:invitation@example.org",
    "DTSTAMP:20261101T000000Z",
    "DTSTART:20261103T090000Z",
    "DTEND:20261103T100000Z",
    "SUMMARY:Meeting",
    "ORGANIZER:mailto:boss@example.com",
    "ATTENDEE;CUTYPE=UNKNOWN;PARTSTAT=ACCEPTED:mailto:me@example.com",
    "ATTENDEE;CUTYPE=UNKNOWN:mailto:other@example.com",
    "END:VEVENT",
    "END:VCALENDAR",
    "",
])


def _deserializer(mail):
    user = User(uid=mail)
    user.mail = mail
    return CalObjectDeserializerIcalApple(
        CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone="UTC")),
        calendar_user=CalendarUser(user=user, owner=user),
    )


def test_copy_of_an_attendee_keeps_the_parameters_apple_rewrites():
    """Apple Calendar answers with CUTYPE=UNKNOWN and without RSVP on the attendees of its copy."""
    (event,) = _deserializer("me@example.com").deserialize_with_update([STORED], ANSWERED)
    assert event.attendees == [replace(STORED.attendees[0], status=AttendeeStatus.ACCEPTED), STORED.attendees[1]]


def test_event_organized_taken_as_written():
    (event,) = _deserializer("boss@example.com").deserialize_with_update([STORED], ANSWERED)
    assert [(attendee.cutype, attendee.rsvp) for attendee in event.attendees] == [(CalUserType.UNKNOWN, False)] * 2


# The invitation with a link attached, which Apple Calendar is shown as its URL
LINKED = replace(STORED, attachments=[CalAttachment(url="https://example.org/map")])


def _with_url(url):
    return ANSWERED.replace("SUMMARY:Meeting", f"SUMMARY:Meeting\r\nURL:{url}")


def test_link_shown_as_url_given_back():
    """The URL Apple Calendar writes back is the link of the event it was shown there."""
    (event,) = _deserializer("me@example.com").deserialize_with_update([LINKED], _with_url("https://example.org/map"))
    assert (event.url, event.attachments) == (None, LINKED.attachments)


def test_link_changed_by_the_organizer():
    (event,) = _deserializer("boss@example.com").deserialize_with_update(
        [LINKED], _with_url("https://example.org/other")
    )
    assert (event.url, event.attachments) == (None, [CalAttachment(url="https://example.org/other")])


def test_link_shown_as_url():
    """The first web page attached is the link Apple Calendar is shown as the URL of the event."""
    pdf = CalAttachment(url="https://example.org/doc.pdf", mime_type="application/pdf")
    page = CalAttachment(url="https://example.org/map")
    event = replace(STORED, attachments=[pdf, page])
    assert CalObjectDeserializerIcalApple.link_shown_as_url(event) is page
    assert CalObjectDeserializerIcalApple.link_shown_as_url(replace(event, url="https://example.org")) is None
    shown = CalObjectDeserializerIcalApple.with_link_as_url(event)
    assert (shown.url, shown.attachments, event.attachments) == ("https://example.org/map", [pdf], [pdf, page])

