"""Unit tests for CalObjectDeserializerIcalOutlook."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from app.auth.User import User
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.module.calendar.serializer.CalObjectDeserializerIcalOutlook import CalObjectDeserializerIcalOutlook

_START = datetime(2026, 11, 3, 9, tzinfo=timezone.utc)

# The VTIMEZONE Outlook writes, under the Windows name of Europe/Paris
_WINDOWS_TIMEZONE = [
    "BEGIN:VTIMEZONE",
    "TZID:Romance Standard Time",
    "BEGIN:STANDARD",
    "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "END:STANDARD",
    "BEGIN:DAYLIGHT",
    "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "END:DAYLIGHT",
    "END:VTIMEZONE",
]

# The copy of an invitation of bob, stored for alice
STORED = CalEvent(
    key="k-invitation",
    uid="invitation@example.org",
    title="Meeting",
    component_type=ComponentType.EVENT,
    date_start=_START,
    date_end=_START + timedelta(hours=1),
    timezone="Europe/Paris",
    description="Agenda",
    organizer=CalOrganizer(email="bob@example.org"),
    attendees=[
        CalAttendee(email="bob@example.org", status=AttendeeStatus.ACCEPTED),
        CalAttendee(email="alice@example.org", name="Alice", status=AttendeeStatus.NEEDS_ACTION, rsvp=True),
    ],
)


def _deserializer(mail):
    user = User(uid=mail)
    user.mail = mail
    return CalObjectDeserializerIcalOutlook(
        CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone="Europe/Paris")),
        calendar_user=CalendarUser(user=user, owner=user),
    )


def _rewritten_by_outlook(*lines):
    """The copy as Outlook with CalDav Synchronizer writes it back once alice accepts it."""
    return "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ddaysoftware.com//NONSGML DDay.iCal 1.0//EN",
        *_WINDOWS_TIMEZONE,
        "BEGIN:VEVENT",
        "UID:invitation@example.org",
        "DTSTAMP:20261101T000000Z",
        "DTSTART;TZID=Romance Standard Time:20261103T100000",
        "DTEND;TZID=Romance Standard Time:20261103T110000",
        "SUMMARY:Meeting",
        "ORGANIZER;SCHEDULE-AGENT=CLIENT:mailto:bob@example.org",
        "ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE;SCHEDULE-AGENT=CLIENT:mailto:bob@example.org",
        "ATTENDEE;CN=alice@example.org;PARTSTAT=ACCEPTED;SCHEDULE-AGENT=CLIENT:mailto:alice@example.org",
        "ATTENDEE;PARTSTAT=NEEDS-ACTION;ROLE=CHAIR;RSVP=TRUE;SCHEDULE-AGENT=CLIENT:mailto:bob@example.org",
        "PRIORITY:5",
        "DESCRIPTION:bob@example.org invites you to the meeting",
        *lines,
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ])


def test_copy_of_an_attendee_keeps_what_outlook_rewrites():
    """Outlook answers again for the organizer, writes it a second time as chair, sets SCHEDULE-AGENT=CLIENT on every
    attendee, the address of alice as her name, a priority, the Windows name of the time zone and the text of the
    invitation mail as description: the copy keeps its own, the answer of alice is taken."""
    (event,) = _deserializer("alice@example.org").deserialize_with_update([STORED], _rewritten_by_outlook())
    assert event.attendees == [STORED.attendees[0], replace(STORED.attendees[1], status=AttendeeStatus.ACCEPTED)]
    assert (event.priority, event.timezone, event.description) == (STORED.priority, "Europe/Paris", "Agenda")
    assert event.date_start == _START


def test_copy_of_an_attendee_keeps_the_organizer_written_in_another_case():
    organizer = CalAttendee(email="Bob@Example.org", status=AttendeeStatus.ACCEPTED)
    stored = replace(
        STORED, organizer=CalOrganizer(email="Bob@Example.org"), attendees=[organizer, STORED.attendees[1]]
    )
    (event,) = _deserializer("alice@example.org").deserialize_with_update([stored], _rewritten_by_outlook())
    assert event.attendees[0] == organizer


def test_copy_of_an_attendee_passes_on_the_answer_of_another_attendee():
    """The answer of another attendee is not given back: the calendar module refuses its change."""
    stored = replace(STORED, attendees=[*STORED.attendees, CalAttendee(email="carol@example.org")])
    ics = _rewritten_by_outlook("ATTENDEE;PARTSTAT=DECLINED:mailto:carol@example.org")
    (event,) = _deserializer("alice@example.org").deserialize_with_update([stored], ics)
    assert event.attendance_status_for("carol@example.org") == AttendeeStatus.DECLINED


def test_copy_of_an_attendee_keeps_an_attendee_outlook_drops():
    """CalDav Synchronizer may leave out an attendee of the invitation: the copy keeps its line, an attendee does not
    take another one off."""
    carol = CalAttendee(email="carol@example.org", status=AttendeeStatus.ACCEPTED)
    stored = replace(STORED, attendees=[*STORED.attendees, carol])
    (event,) = _deserializer("alice@example.org").deserialize_with_update([stored], _rewritten_by_outlook())
    answered = replace(stored.attendees[1], status=AttendeeStatus.ACCEPTED)
    assert event.attendees == [stored.attendees[0], answered, carol]


def test_event_organized_taken_as_written():
    (event,) = _deserializer("bob@example.org").deserialize_with_update([STORED], _rewritten_by_outlook())
    assert (event.priority, len(event.attendees)) == (5, 3)


def test_copy_of_an_attendee_answered_drops_the_proposal():
    """A new answer replaces the time alice proposed from another client: Outlook never writes it."""
    proposing = replace(STORED.attendees[1], proposed_date_start=_START + timedelta(hours=2))
    stored = replace(STORED, attendees=[STORED.attendees[0], proposing])
    (event,) = _deserializer("alice@example.org").deserialize_with_update([stored], _rewritten_by_outlook())
    assert event.proposed_start_for("alice@example.org") is None
