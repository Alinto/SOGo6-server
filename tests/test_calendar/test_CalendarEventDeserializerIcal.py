"""
Unit tests for CalEventDeserializerIcal.
RFC 5545 Section 4 examples: https://icalendar.org/iCalendar-RFC-5545/4-icalendar-object-examples.html
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.module.calendar.model.enums.AttendeeRole import AttendeeRole
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from tests.test_calendar.ical_examples import (
    ICAL_EXAMPLE_1,
    ICAL_EXAMPLE_2,
    ICAL_EXAMPLE_3,
    ICAL_EXAMPLE_4,
)

ICAL_ALLDAY = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "DTSTAMP:20240101T000000Z\r\n"
    "UID:allday@test.com\r\n"
    "DTSTART;VALUE=DATE:20240315\r\n"
    "DTEND;VALUE=DATE:20240316\r\n"
    "SUMMARY:All-Day Event\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)

ICAL_RRULE = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "DTSTAMP:20240101T000000Z\r\n"
    "UID:rrule@test.com\r\n"
    "DTSTART:20240101T090000Z\r\n"
    "DTEND:20240101T100000Z\r\n"
    "SUMMARY:Weekly Monday Meeting\r\n"
    "RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=10\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)

ICAL_VALARM = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "DTSTAMP:20240101T000000Z\r\n"
    "UID:alarm@test.com\r\n"
    "DTSTART:20240315T090000Z\r\n"
    "DTEND:20240315T100000Z\r\n"
    "SUMMARY:Meeting with Alarm\r\n"
    "BEGIN:VALARM\r\n"
    "ACTION:DISPLAY\r\n"
    "TRIGGER:-PT15M\r\n"
    "DESCRIPTION:Reminder\r\n"
    "END:VALARM\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)

ICAL_TEXT_ESCAPE = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "DTSTAMP:20240101T000000Z\r\n"
    "UID:escape@test.com\r\n"
    "DTSTART:20240101T090000Z\r\n"
    "DTEND:20240101T100000Z\r\n"
    "SUMMARY:Meeting\\; Planning\\, Review\r\n"
    "DESCRIPTION:Line one\\nLine two\\\\backslash\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


@pytest.fixture
def deserializer():
    """Return a fresh deserializer instance."""
    return CalEventDeserializerIcal()


# ==========================================================================
# Example 1 - Three-Day Conference
# ==========================================================================

def test_example1_uid(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert event.uid == "uid1@example.com"


def test_example1_title(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert event.title == "Networld+Interop Conference"


def test_example1_dates(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert event.date_start == datetime(1996, 9, 18, 14, 30, 0, tzinfo=timezone.utc)
    assert event.date_end == datetime(1996, 9, 20, 22, 0, 0, tzinfo=timezone.utc)
    assert not event.all_day


def test_example1_organizer(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert event.organizer is not None
    assert event.organizer.email == "jsmith@example.com"


def test_example1_status(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert event.status == EventStatus.CONFIRMED


def test_example1_categories(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert event.categories == ["CONFERENCE"]


def test_example1_description_unescaping(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert event.description is not None
    # \n escape sequences in TEXT must be unescaped to actual newlines
    assert "\n" in event.description
    # \, must be unescaped to a plain comma
    assert "Atlanta, Georgia" in event.description
    assert "Exhibit" in event.description


def test_example1_description_unfolding(deserializer):
    # The DESCRIPTION is folded across multiple lines; unfolding must produce continuous text
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert "Congress Center" in event.description


# ==========================================================================
# Example 2 - Group-Scheduled Meeting with Timezone
# ==========================================================================

def test_example2_uid(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_2)
    assert event.uid == "guid-1.example.com"


def test_example2_title_and_location(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_2)
    assert event.title == "XYZ Project Review"
    assert event.location == "1CP Conference Room 4350"


def test_example2_timezone_conversion(deserializer):
    # 1998-03-12 is before US DST (started 1998-04-05), so NY is at UTC-5 (EST)
    # 08:30 EST = 13:30 UTC, 09:30 EST = 14:30 UTC
    event = deserializer.deserialize(ICAL_EXAMPLE_2)
    assert event.date_start == datetime(1998, 3, 12, 13, 30, 0, tzinfo=timezone.utc)
    assert event.date_end == datetime(1998, 3, 12, 14, 30, 0, tzinfo=timezone.utc)
    assert event.timezone == "America/New_York"
    assert not event.all_day


def test_example2_attendee(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_2)
    assert len(event.attendees) == 1
    attendee = event.attendees[0]
    assert attendee.email == "employee-a@example.com"
    assert attendee.role == AttendeeRole.REQUIRED
    assert attendee.cutype == CalUserType.GROUP
    assert attendee.rsvp is True


def test_example2_visibility_and_created(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_2)
    assert event.visibility == EventVisibility.PUBLIC
    assert event.created_at == datetime(1998, 3, 9, 13, 0, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "line, visibility",
    [("", EventVisibility.PUBLIC), ("CLASS:X-SECRET\r\n", EventVisibility.PRIVATE)],
)
def test_class_unknown_is_private(deserializer, line, visibility):
    """A CLASS the server does not know is read as PRIVATE, an absent one as PUBLIC (RFC 5545 section 3.8.1.3)."""
    event = deserializer.deserialize(ICAL_ALLDAY.replace("SUMMARY:", line + "SUMMARY:"))
    assert event.visibility == visibility


def test_example2_categories(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_2)
    assert event.categories == ["MEETING"]


# ==========================================================================
# Example 3 - Multiple Categories and URI Attachment
# ==========================================================================

def test_example3_uid_and_sequence(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_3)
    assert event.uid == "uid3@example.com"
    assert event.sequence == 0


def test_example3_categories(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_3)
    assert "MEETING" in event.categories
    assert "PROJECT" in event.categories
    assert len(event.categories) == 2


def test_example3_attachment(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_3)
    assert len(event.attachments) == 1
    attach = event.attachments[0]
    assert attach.url == "ftp://example.com/pub/conf/bkgrnd.ps"
    assert attach.mime_type == "application/postscript"


def test_organizer_written_twice(deserializer):
    """Thunderbird writes the ORGANIZER of an event a second time when it invites someone to it: the first is read."""
    text = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\nBEGIN:VEVENT\r\nUID:org@test\r\n"
        "DTSTAMP:20261222T144848Z\r\nDTSTART:20261222T093000Z\r\nDTEND:20261222T094500Z\r\n"
        "ORGANIZER:mailto:boss@example.org\r\nORGANIZER:mailto:boss@example.org\r\n"
        "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:bob@example.org\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    event = deserializer.deserialize(text)
    assert (event.organizer.email, [a.email for a in event.attendees]) == ("boss@example.org", ["bob@example.org"])


_BINARY_ATTACH = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\nBEGIN:VEVENT\r\nUID:bin@test\r\n"
    "DTSTAMP:20260601T090000Z\r\nDTSTART:20260601T090000Z\r\nDTEND:20260601T100000Z\r\n"
    "ATTACH;ENCODING=BASE64;VALUE=BINARY;FMTTYPE=application/pdf;{param}:cGRm\r\n"
    "END:VEVENT\r\nEND:VCALENDAR\r\n"
)


def test_binary_attach_filename(deserializer):
    attach = deserializer.deserialize(_BINARY_ATTACH.format(param="FILENAME=a.pdf")).attachments[0]
    assert (attach.data, attach.filename, attach.mime_type) == (b"pdf", "a.pdf", "application/pdf")


def test_binary_attach_keeps_binary_bytes(deserializer):
    text = _BINARY_ATTACH.format(param="FILENAME=a.png").replace(":cGRm", ":iVBORw0KGgo=")
    assert deserializer.deserialize(text).attachments[0].data == b"\x89PNG\r\n\x1a\n"


def test_binary_attach_apple_filename(deserializer):
    attach = deserializer.deserialize(_BINARY_ATTACH.format(param="X-APPLE-FILENAME=b.pdf")).attachments[0]
    assert attach.filename == "b.pdf"


def test_cid_attach_left_out(deserializer):
    """An ATTACH citing a part of its mail (cid:) designates nothing once read; the others are kept."""
    text = _BINARY_ATTACH.replace(
        "ATTACH;ENCODING=BASE64;VALUE=BINARY;FMTTYPE=application/pdf;{param}:cGRm\r\n",
        "ATTACH;FILENAME=a.pdf:cid:f0@example.com\r\nATTACH:https://example.com/a.pdf\r\n",
    )
    assert [attach.url for attach in deserializer.deserialize(text).attachments] == ["https://example.com/a.pdf"]


def test_example3_attendee(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_3)
    assert len(event.attendees) == 1
    assert event.attendees[0].email == "jsmith@example.com"
    assert event.attendees[0].rsvp is True


def test_example3_description_continuation(deserializer):
    # DESCRIPTION is folded and contains a \n TEXT escape
    event = deserializer.deserialize(ICAL_EXAMPLE_3)
    assert event.description is not None
    assert "interoperability" in event.description
    assert "iCalendar" in event.description
    # The \n TEXT escape in the RFC example is unescaped to an actual newline
    assert "\n" in event.description


# ==========================================================================
# All-day event (DATE value type)
# ==========================================================================

def test_allday_flag(deserializer):
    event = deserializer.deserialize(ICAL_ALLDAY)
    assert event.all_day is True


def test_allday_dates(deserializer):
    event = deserializer.deserialize(ICAL_ALLDAY)
    assert event.date_start.year == 2024
    assert event.date_start.month == 3
    assert event.date_start.day == 15


# ==========================================================================
# RRULE
# ==========================================================================

def test_rrule_frequency(deserializer):
    event = deserializer.deserialize(ICAL_RRULE)
    assert event.recurrence_rule is not None
    assert event.recurrence_rule.frequency == RecurrenceFrequency.WEEKLY


def test_rrule_byday_and_count(deserializer):
    event = deserializer.deserialize(ICAL_RRULE)
    rule = event.recurrence_rule
    assert rule.by_day == ["MO"]
    assert rule.count == 10
    assert rule.until is None


@pytest.mark.parametrize("interval", ["0", "-1"])
def test_rrule_interval_not_positive_is_dropped(deserializer, interval):
    ics = _component_ics(
        "VEVENT", "DTSTART:20260105T090000Z", "DTEND:20260105T100000Z",
        f"RRULE:FREQ=DAILY;INTERVAL={interval};BYMONTH=2;BYMONTHDAY=30",
    )
    assert deserializer.deserialize(ics).recurrence_rule is None


@pytest.mark.parametrize("part", ["BYHOUR=24", "BYHOUR=-1", "BYMINUTE=60", "BYSECOND=61"])
def test_rrule_time_out_of_range_is_dropped(deserializer, part):
    ics = _component_ics(
        "VEVENT", "DTSTART:20260105T090000Z", "DTEND:20260105T100000Z", f"RRULE:FREQ=DAILY;{part}",
    )
    assert deserializer.deserialize(ics).recurrence_rule is None


@pytest.mark.parametrize("seconds, expected", [("0,60", [0, 59]), ("59,60", [59])])
def test_rrule_leap_second_read_as_59(deserializer, seconds, expected):
    ics = _component_ics(
        "VEVENT", "DTSTART:20260105T090000Z", "DTEND:20260105T100000Z", f"RRULE:FREQ=DAILY;BYSECOND={seconds}",
    )
    assert deserializer.deserialize(ics).recurrence_rule.by_second == expected


# ==========================================================================
# VALARM
# ==========================================================================

def test_valarm_popup(deserializer):
    event = deserializer.deserialize(ICAL_VALARM)
    assert len(event.reminders) == 1
    reminder = event.reminders[0]
    assert reminder.method == ReminderMethod.POPUP
    assert reminder.minutes_before == 15


@pytest.mark.parametrize(
    "trigger, minutes_before",
    [
        ("TRIGGER;VALUE=DATE-TIME:20240315T083000Z", 30),
        ("TRIGGER;VALUE=TIME:090000", 0),
        ("TRIGGER;VALUE=PERIOD:20240315T080000Z/PT1H", 0),
    ],
)
def test_valarm_converted(deserializer, trigger, minutes_before):
    event = deserializer.deserialize(ICAL_VALARM.replace("TRIGGER:-PT15M", trigger))
    assert event.reminders[0].minutes_before == minutes_before


def test_valarm_none_kept(deserializer):
    """The alarm Apple Calendar writes when the default alarm is off (RFC 9074): ACTION:NONE at a date."""
    ics = ICAL_VALARM.replace("ACTION:DISPLAY", "ACTION:NONE").replace(
        "TRIGGER:-PT15M", "TRIGGER;VALUE=DATE-TIME:19760401T005545Z"
    )
    reminder = deserializer.deserialize(ics).reminders[0]
    assert reminder.method == ReminderMethod.NONE
    assert reminder.trigger_at == datetime(1976, 4, 1, 0, 55, 45, tzinfo=timezone.utc)


def test_email_and_cutype_parameters_kept(deserializer):
    """Apple Calendar writes EMAIL (RFC 7986) on the organizer and the attendees, and CUTYPE=INDIVIDUAL."""
    ics = ICAL_VALARM.replace(
        "SUMMARY:Meeting with Alarm\r\n",
        "SUMMARY:Meeting with Alarm\r\n"
        'ORGANIZER;CN="Didy";EMAIL="dude@example.org":mailto:dude@example.org\r\n'
        'ATTENDEE;CN="Bob";CUTYPE=INDIVIDUAL;EMAIL="bob@example.org":mailto:bob@example.org\r\n'
        "ATTENDEE:mailto:carol@example.org\r\n",
    )
    event = deserializer.deserialize(ics)
    assert event.organizer.email_param == "dude@example.org"
    assert [(a.email_param, a.cutype_explicit) for a in event.attendees] == [("bob@example.org", True), (None, False)]


def test_valarm_of_a_task_without_start(deserializer):
    task = deserializer.deserialize(ICAL_EXAMPLE_4)
    trigger = task.date_start - timedelta(minutes=task.reminders[0].minutes_before)
    assert trigger == datetime(1998, 4, 3, 12, 0, tzinfo=timezone.utc)


# ==========================================================================
# TEXT escaping (§3.3.11)
# ==========================================================================

def test_text_unescape_semicolon_and_comma(deserializer):
    event = deserializer.deserialize(ICAL_TEXT_ESCAPE)
    assert event.title == "Meeting; Planning, Review"


def test_text_unescape_newline_and_backslash(deserializer):
    event = deserializer.deserialize(ICAL_TEXT_ESCAPE)
    assert event.description == "Line one\nLine two\\backslash"


# ==========================================================================
# EXDATE
# ==========================================================================

ICAL_EXDATE = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "DTSTAMP:20260101T000000Z\r\n"
    "UID:exdate@test.com\r\n"
    "DTSTART:20260105T090000Z\r\n"
    "DTEND:20260105T100000Z\r\n"
    "SUMMARY:Daily Meeting\r\n"
    "RRULE:FREQ=DAILY;COUNT=5\r\n"
    "EXDATE:20260106T090000Z,20260108T090000Z\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def test_exdate_parsed(deserializer):
    event = deserializer.deserialize(ICAL_EXDATE)
    assert event.recurrence_exceptions is not None
    assert len(event.recurrence_exceptions) == 2
    excluded = {dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt for dt in event.recurrence_exceptions}
    assert datetime(2026, 1, 6, 9, 0, 0, tzinfo=timezone.utc) in excluded
    assert datetime(2026, 1, 8, 9, 0, 0, tzinfo=timezone.utc) in excluded


# ==========================================================================
# RECURRENCE-ID
# ==========================================================================

ICAL_RECURRENCE_ID = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "DTSTAMP:20260101T000000Z\r\n"
    "UID:recurrence-id@test.com\r\n"
    "DTSTART:20260105T090000Z\r\n"
    "DTEND:20260105T100000Z\r\n"
    "SUMMARY:Daily Meeting\r\n"
    "RRULE:FREQ=DAILY;COUNT=3\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "DTSTAMP:20260101T000000Z\r\n"
    "UID:recurrence-id@test.com\r\n"
    "RECURRENCE-ID:20260106T090000Z\r\n"
    "DTSTART:20260106T100000Z\r\n"
    "DTEND:20260106T110000Z\r\n"
    "SUMMARY:Modified Jan 6\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def test_recurrence_id_parsed(deserializer):
    """Override VEVENT must have recurrence_id pointing to the original occurrence datetime."""
    events_deserializer = CalEventsDeserializerIcal(deserializer)
    events = events_deserializer.deserialize(ICAL_RECURRENCE_ID)

    overrides = [e for e in events if e.recurrence_id is not None]
    assert len(overrides) == 1
    override = overrides[0]
    assert override.uid == "recurrence-id@test.com"
    assert override.title == "Modified Jan 6"
    recurrence_id = override.recurrence_id
    if recurrence_id.tzinfo is None:
        recurrence_id = recurrence_id.replace(tzinfo=timezone.utc)
    assert recurrence_id == datetime(2026, 1, 6, 9, 0, 0, tzinfo=timezone.utc)


# ==========================================================================
# VTODO
# ==========================================================================

ICAL_VTODO_FULL = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VTODO\r\n"
    "DTSTAMP:20260101T000000Z\r\n"
    "UID:todo@test.com\r\n"
    "DTSTART:20260101T090000Z\r\n"
    "DUE:20260131T235959Z\r\n"
    "SUMMARY:Prepare report\r\n"
    "STATUS:IN-PROCESS\r\n"
    "PERCENT-COMPLETE:50\r\n"
    "COMPLETED:20260115T120000Z\r\n"
    "CLASS:PRIVATE\r\n"
    "END:VTODO\r\n"
    "END:VCALENDAR\r\n"
)

ICAL_VTODO_NO_STATUS = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VTODO\r\n"
    "DTSTAMP:20260101T000000Z\r\n"
    "UID:todo-nostatus@test.com\r\n"
    "DUE:20260131T235959Z\r\n"
    "SUMMARY:Task without status\r\n"
    "END:VTODO\r\n"
    "END:VCALENDAR\r\n"
)


def test_vtodo_component_type(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_4)
    assert event.component_type == ComponentType.TASK


def test_vtodo_uid(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_4)
    assert event.uid == "uid4@example.com"


def test_vtodo_title(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_4)
    assert event.title == "Submit Income Taxes"


def test_vtodo_status_needs_action(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_4)
    assert event.status == EventStatus.NEEDS_ACTION


def test_vtodo_due_maps_to_date_end(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_4)
    # DUE:19980415T000000 (naive -> UTC)
    assert event.date_end == datetime(1998, 4, 15, 0, 0, 0, tzinfo=timezone.utc)


def test_vtodo_status_in_process(deserializer):
    event = deserializer.deserialize(ICAL_VTODO_FULL)
    assert event.status == EventStatus.IN_PROCESS


def test_vtodo_percent_complete(deserializer):
    event = deserializer.deserialize(ICAL_VTODO_FULL)
    assert event.percent_complete == 50


def test_vtodo_completed_at(deserializer):
    event = deserializer.deserialize(ICAL_VTODO_FULL)
    assert event.completed_at == datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)


def test_vtodo_no_status_defaults_to_needs_action(deserializer):
    event = deserializer.deserialize(ICAL_VTODO_NO_STATUS)
    assert event.status == EventStatus.NEEDS_ACTION


def test_vevent_component_type(deserializer):
    event = deserializer.deserialize(ICAL_EXAMPLE_1)
    assert event.component_type == ComponentType.EVENT


# ==========================================================================
# PRIORITY (RFC 5545 §3.8.1.9)
# ==========================================================================

_ICAL_PRIORITY = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "DTSTAMP:20240101T000000Z\r\n"
    "UID:prio@test.com\r\n"
    "DTSTART:20240101T090000Z\r\n"
    "DTEND:20240101T100000Z\r\n"
    "SUMMARY:Priority Event\r\n"
    "PRIORITY:5\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def test_priority_parsed(deserializer):
    event = deserializer.deserialize(_ICAL_PRIORITY)
    assert event.priority == 5


def test_priority_defaults_to_zero_when_absent(deserializer):
    event = deserializer.deserialize(ICAL_ALLDAY)
    assert event.priority == 0


def test_priority_clamped_to_rfc_range(deserializer):
    ics_above = _ICAL_PRIORITY.replace("PRIORITY:5", "PRIORITY:42")
    ics_below = _ICAL_PRIORITY.replace("PRIORITY:5", "PRIORITY:-3")
    assert deserializer.deserialize(ics_above).priority == 9
    assert deserializer.deserialize(ics_below).priority == 0


# ========== Tests for the properties kept in extra_properties ==========

ICAL_EXTRA = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:extra@test.com\r\n"
    "DTSTART:20240315T090000Z\r\n"
    "DTEND:20240315T100000Z\r\n"
    "X-MICROSOFT-CDO-BUSYSTATUS:WORKINGELSEWHERE\r\n"
    "X-APPLE-CALENDAR-COLOR:#FF0000\r\n"
    "GEO:48.85;2.35\r\n"
    "X-ALT-DESC;FMTTYPE=text/html:<p>a\\, b</p>\r\n"
    "X-MS-OLK-ORIGINALSTART;TZID=Europe/Paris:20240315T100000\r\n"
    "BEGIN:VALARM\r\n"
    "ACTION:DISPLAY\r\n"
    "TRIGGER:-PT15M\r\n"
    "X-WR-ALARMUID:alarm-1\r\n"
    "END:VALARM\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)
EXTRA = {
    "X-MICROSOFT-CDO-BUSYSTATUS": "WORKINGELSEWHERE",
    "X-ALT-DESC;FMTTYPE=text/html": "<p>a\\, b</p>",
    "X-MS-OLK-ORIGINALSTART": "20240315T100000",
}


def test_extra_properties(deserializer):
    assert deserializer.deserialize(ICAL_EXTRA).extra_properties == EXTRA


def test_extra_properties_unfiltered(deserializer, monkeypatch):
    monkeypatch.setattr("app.module.calendar.serializer.CalEventDeserializerIcal.EXTRA_PROPERTIES_PREFIXES", None)
    assert deserializer.deserialize(ICAL_EXTRA).extra_properties == EXTRA | {"GEO": "48.85;2.35"}


# ========== Tests for the default time zone ==========

def _component_ics(component, *lines):
    content = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//EN", f"BEGIN:{component}", "UID:dates@test.com",
               "DTSTAMP:20261201T080000Z", *lines, f"END:{component}", "END:VCALENDAR", ""]
    return "\r\n".join(content)


def _utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("default_timezone", "dtstart", "expected_start", "expected_timezone"),
    [
        (None, "DTSTART:20261210T100000", _utc(2026, 12, 10, 10), "UTC"),
        ("Europe/Paris", "DTSTART:20261210T100000", _utc(2026, 12, 10, 9), "Europe/Paris"),
        ("Europe/Paris", "DTSTART:20261210T100000Z", _utc(2026, 12, 10, 10), "Europe/Paris"),
        ("Europe/Paris", "DTSTART;VALUE=DATE:20261210", _utc(2026, 12, 10), "Europe/Paris"),
        ("Europe/Paris", "DTSTART;TZID=America/New_York:20261210T100000", _utc(2026, 12, 10, 15), "America/New_York"),
    ],
)
def test_default_timezone(default_timezone, dtstart, expected_start, expected_timezone):
    event = CalEventDeserializerIcal(default_timezone=default_timezone).deserialize(_component_ics("VEVENT", dtstart))
    assert (event.date_start, event.timezone) == (expected_start, expected_timezone)


@pytest.mark.parametrize(
    ("dtstart", "hour"),
    # The floating dates of an event are read in its own time zone, else in the default one
    [("DTSTART:20261210T100000", 9), ("DTSTART;TZID=America/New_York:20261210T100000", 15)],
)
def test_default_timezone_floating_recurrence(dtstart, hour):
    event = CalEventDeserializerIcal(default_timezone="Europe/Paris").deserialize(
        _component_ics(
            "VEVENT",
            dtstart,
            "RRULE:FREQ=DAILY;UNTIL=20261220T100000",
            "RDATE:20261225T100000",
            "EXDATE:20261211T100000",
        )
    )
    assert event.recurrence_rule.until == _utc(2026, 12, 20, hour)
    assert event.recurrence_rule.additional_dates == [_utc(2026, 12, 25, hour)]
    assert event.recurrence_exceptions == [_utc(2026, 12, 11, hour)]


def test_default_timezone_utc_properties():
    # CREATED, LAST-MODIFIED and COMPLETED are in UTC (RFC 5545 sections 3.8.7 and 3.8.2.1): a floating one stays as is
    task = CalEventDeserializerIcal(default_timezone="Europe/Paris").deserialize(
        _component_ics("VTODO", "CREATED:20261130T090000", "LAST-MODIFIED:20261201T090000", "COMPLETED:20261202T090000")
    )
    assert (task.created_at, task.updated_at, task.completed_at) == (
        _utc(2026, 11, 30, 9),
        _utc(2026, 12, 1, 9),
        _utc(2026, 12, 2, 9),
    )


@pytest.mark.parametrize("component", ["VEVENT", "VTODO"])
@pytest.mark.parametrize("recurrence", ["RRULE:FREQ=WEEKLY", "RDATE:20261217T100000Z"])
def test_utc_series_computed_in_utc(component, recurrence):
    """A series starting at a UTC time is computed in UTC (RFC 5545 section 3.3.10), not in the default time zone,
    which is the one of the floating dates: at 10:00Z the whole year."""
    event = CalEventDeserializerIcal(default_timezone="Europe/Paris").deserialize(
        _component_ics(component, "DTSTART:20261210T100000Z", recurrence)
    )
    assert (event.date_start, event.timezone) == (_utc(2026, 12, 10, 10), "UTC")


# ========== Tests for the Windows time zones ==========

# As Outlook writes Europe/Paris, under its Windows name
OUTLOOK_TIMEZONE = [
    "BEGIN:VTIMEZONE", "TZID:Romance Standard Time",
    "BEGIN:STANDARD", "DTSTART:16010101T030000", "TZOFFSETFROM:+0200", "TZOFFSETTO:+0100",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10", "END:STANDARD",
    "BEGIN:DAYLIGHT", "DTSTART:16010101T020000", "TZOFFSETFROM:+0100", "TZOFFSETTO:+0200",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3", "END:DAYLIGHT",
    "END:VTIMEZONE",
]


def _outlook_ics(*lines):
    content = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:Microsoft Exchange Server 2010", *OUTLOOK_TIMEZONE,
               "BEGIN:VEVENT", "UID:outlook@test.com", "DTSTAMP:20261201T080000Z", *lines, "END:VEVENT",
               "END:VCALENDAR", ""]
    return "\r\n".join(content)


def test_windows_timezone_read_as_iana(deserializer):
    """Outlook names its time zones as Windows does: the event takes the IANA one, in which its series is computed
    (RFC 5545 section 3.3.10), instead of a name read as UTC."""
    event = deserializer.deserialize(
        _outlook_ics("DTSTART;TZID=Romance Standard Time:20261210T100000", "RRULE:FREQ=WEEKLY")
    )
    assert (event.date_start, event.timezone) == (_utc(2026, 12, 10, 9), "Europe/Paris")


def test_windows_timezone_of_the_floating_dates():
    event = CalEventDeserializerIcal(default_timezone="UTC").deserialize(
        _outlook_ics("DTSTART;TZID=Romance Standard Time:20261210T100000", "RRULE:FREQ=DAILY;UNTIL=20261220T100000")
    )
    assert event.recurrence_rule.until == _utc(2026, 12, 20, 9)


def test_iana_timezone_kept(deserializer):
    """A TZID already IANA is kept, UTC included, which Windows names Etc/UTC."""
    event = deserializer.deserialize(_component_ics("VEVENT", "DTSTART;TZID=UTC:20261210T100000"))
    assert event.timezone == "UTC"


# ========== Tests for the dates of a VTODO ==========

@pytest.mark.parametrize(
    ("lines", "expected_start", "expected_end", "expected_all_day"),
    [
        (["DTSTART:20261210T100000Z", "DUE:20261211T100000Z"], _utc(2026, 12, 10, 10), _utc(2026, 12, 11, 10), False),
        (["DTSTART:20261210T100000Z", "DURATION:PT2H"], _utc(2026, 12, 10, 10), _utc(2026, 12, 10, 12), False),
        (["DTSTART:20261210T100000Z"], _utc(2026, 12, 10, 10), None, False),
        (["DUE:20261211T100000Z"], _utc(2026, 12, 11, 10), _utc(2026, 12, 11, 10), False),
        (["DUE;VALUE=DATE:20261211"], _utc(2026, 12, 11), _utc(2026, 12, 11), True),
        (["CREATED:20261130T090000Z"], _utc(2026, 11, 30, 9), None, False),
        ([], _utc(2026, 12, 1, 8), None, False),
    ],
)
def test_vtodo_dates(deserializer, lines, expected_start, expected_end, expected_all_day):
    task = deserializer.deserialize(_component_ics("VTODO", *lines))
    assert (task.date_start, task.date_end, task.all_day) == (expected_start, expected_end, expected_all_day)


def test_vtodo_timezone_of_due(deserializer):
    task = deserializer.deserialize(_component_ics("VTODO", "DUE;TZID=Europe/Paris:20261211T100000"))
    assert (task.date_end, task.timezone) == (_utc(2026, 12, 11, 9), "Europe/Paris")


# ========== Tests for SCHEDULE-AGENT ==========


@pytest.mark.parametrize(
    ("parameter", "expected"),
    # Absent, the server schedules; a value the server does not know is read as NONE (RFC 6638 section 7.1)
    [
        ("", ScheduleAgent.SERVER),
        (";SCHEDULE-AGENT=CLIENT", ScheduleAgent.CLIENT),
        (";SCHEDULE-AGENT=X-A", ScheduleAgent.NONE),
    ],
)
def test_schedule_agent(parameter, expected):
    event = CalEventDeserializerIcal().deserialize(
        _component_ics(
            "VEVENT",
            "DTSTART:20261210T100000Z",
            f"ORGANIZER{parameter}:mailto:alice@example.org",
            f"ATTENDEE{parameter}:mailto:bob@example.org",
        )
    )
    assert (event.organizer.schedule_agent, event.attendees[0].schedule_agent) == (expected, expected)


def test_alarm_properties_kept():
    # What a client writes to remember an alarm dismissed (RFC 9074) comes back as it was written
    event = CalEventDeserializerIcal().deserialize(
        _component_ics(
            "VEVENT",
            "DTSTART:20261210T100000Z",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "TRIGGER:-PT15M",
            "DESCRIPTION:Reminder",
            "UID:alarm-1",
            "ACKNOWLEDGED:20261210T094600Z",
            "X-WR-ALARMUID:alarm-1",
            "END:VALARM",
        )
    )
    assert event.reminders[0].extra_properties == {
        "UID": "alarm-1",
        "ACKNOWLEDGED": "20261210T094600Z",
        "X-WR-ALARMUID": "alarm-1",
    }


def test_parse_attendee_proposed_new_time():
    """Apple Calendar writes the time an attendee proposes on its line, the start in UTC."""
    event = CalEventDeserializerIcal().deserialize(
        _component_ics(
            "VEVENT",
            "DTSTART:20261213T163000Z",
            "ORGANIZER:mailto:alice@example.org",
            'ATTENDEE;PARTSTAT=TENTATIVE;TO-ALL-PROPOSED-NEW-TIME="DTSTART:20261213T173000Z;STATUS:;":mailto:bob@'
            "example.org",
        )
    )
    assert event.attendees[0].proposed_date_start == _utc(2026, 12, 13, 17, 30)


@pytest.mark.parametrize("value", ["STATUS:;", "DTSTART:20261213;STATUS:;", "abc"])
def test_parse_attendee_proposed_new_time_unreadable(value):
    event = CalEventDeserializerIcal().deserialize(
        _component_ics(
            "VEVENT",
            "DTSTART:20261213T163000Z",
            "ORGANIZER:mailto:alice@example.org",
            f'ATTENDEE;TO-ALL-PROPOSED-NEW-TIME="{value}":mailto:bob@example.org',
        )
    )
    assert event.attendees[0].proposed_date_start is None


def test_parse_task_attendee_proposed_new_time_dropped():
    """A task holds no time proposed: an attendee proposes one for an event only."""
    task = CalEventDeserializerIcal().deserialize(
        _component_ics(
            "VTODO",
            "DTSTART:20261213T163000Z",
            "ORGANIZER:mailto:alice@example.org",
            'ATTENDEE;PARTSTAT=TENTATIVE;TO-ALL-PROPOSED-NEW-TIME="DTSTART:20261213T173000Z;STATUS:;":mailto:bob@'
            "example.org",
        )
    )
    assert (task.component_type, task.attendees[0].email, task.attendees[0].proposed_date_start) == (
        ComponentType.TASK, "bob@example.org", None
    )


@pytest.mark.parametrize("part", [
    "BYMONTH=13", "BYMONTH=0", "BYMONTHDAY=0", "BYMONTHDAY=32", "BYMONTHDAY=-32", "BYYEARDAY=367",
    "BYWEEKNO=54", "BYSETPOS=0", "BYSETPOS=367", "COUNT=0",
])
def test_rrule_part_out_of_range_is_dropped(deserializer, part):
    ics = _component_ics(
        "VEVENT", "DTSTART:20260105T090000Z", "DTEND:20260105T100000Z", f"RRULE:FREQ=YEARLY;{part}",
    )
    assert deserializer.deserialize(ics).recurrence_rule is None
