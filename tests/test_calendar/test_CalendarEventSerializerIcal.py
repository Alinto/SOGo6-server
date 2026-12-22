"""
Tests unitaires pour CalEventSerializerIcal.
Verifie la conformite RFC 5545 des proprietes, de l'encodage TEXT et du folding.
"""
import dataclasses
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeRole import AttendeeRole
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal


def _unfolded_lines(ical_text: str) -> list[str]:
    """Renvoie les content lines d'un texte iCal, apres unfolding et normalisation CRLF."""
    normalized = ical_text.replace("\r\n", "\n").replace("\r", "\n")
    unfolded = re.sub(r"\n[ \t]", "", normalized)
    return [line for line in unfolded.splitlines() if line]


def _has_line(ical_text: str, line: str) -> bool:
    """Verifie qu'une content line exacte est presente apres unfolding."""
    return line in _unfolded_lines(ical_text)


@pytest.fixture
def serializer():
    """Fournit une instance fraiche du serialiseur."""
    return CalEventSerializerIcal()


@pytest.fixture
def minimal_event():
    """Evenement minimal avec seulement les champs obligatoires."""
    return CalEvent(
        uid="test-uid@example.com",
        title="Test Event",
        date_start=datetime(2024, 3, 15, 9, 0, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 3, 15, 10, 0, 0, tzinfo=timezone.utc),
    )


# ==========================================================================
# Structure VCALENDAR / VEVENT
# ==========================================================================

def test_vcalendar_envelope(serializer, minimal_event):
    output = serializer.serialize(minimal_event)
    assert output.startswith("BEGIN:VCALENDAR\r\n")
    assert output.endswith("END:VCALENDAR\r\n")
    assert _has_line(output, "VERSION:2.0")
    assert _has_line(output, "CALSCALE:GREGORIAN")
    assert _has_line(output, "BEGIN:VEVENT")
    assert _has_line(output, "END:VEVENT")


def test_crlf_line_endings(serializer, minimal_event):
    output = serializer.serialize(minimal_event)
    # Chaque content line (avant folding) doit se terminer par CRLF
    assert "\r\n" in output
    # Pas de LF nu en dehors des continuations
    lines = output.split("\r\n")
    for line in lines[:-1]:  # last element is empty string after final CRLF
        assert "\n" not in line


def test_required_vevent_properties(serializer, minimal_event):
    output = serializer.serialize(minimal_event)
    assert _has_line(output, "UID:test-uid@example.com")
    assert _has_line(output, "SUMMARY:Test Event")
    assert _has_line(output, "DTSTART:20240315T090000Z")
    assert _has_line(output, "DTEND:20240315T100000Z")
    # DTSTAMP est obligatoire (RFC 5545 §3.6.1) - presence suffisante, valeur dynamique
    lines = _unfolded_lines(output)
    assert any(ln.startswith("DTSTAMP:") for ln in lines)


# ==========================================================================
# Proprietes optionnelles
# ==========================================================================

def test_optional_text_properties(serializer):
    event = CalEvent(
        uid="opt@test.com",
        title="With Optionals",
        date_start=datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 11, 0, tzinfo=timezone.utc),
        description="A description.",
        location="Room 101",
        url="https://example.com",
        sequence=3,
    )
    output = serializer.serialize(event)
    assert _has_line(output, "DESCRIPTION:A description.")
    assert _has_line(output, "LOCATION:Room 101")
    assert _has_line(output, "URL:https://example.com")
    assert _has_line(output, "SEQUENCE:3")


def test_status_and_visibility(serializer):
    event = CalEvent(
        uid="sv@test.com",
        title="Status Test",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        status=EventStatus.TENTATIVE,
        visibility=EventVisibility.PRIVATE,
        show_as=ShowAs.FREE,
    )
    output = serializer.serialize(event)
    assert _has_line(output, "STATUS:TENTATIVE")
    assert _has_line(output, "CLASS:PRIVATE")
    assert _has_line(output, "TRANSP:TRANSPARENT")


def test_show_as_out_of_office(serializer):
    event = CalEvent(
        uid="ooo@test.com",
        title="OOO",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        show_as=ShowAs.OUT_OF_OFFICE,
    )
    output = serializer.serialize(event)
    assert _has_line(output, "TRANSP:OPAQUE")
    assert _has_line(output, "X-MICROSOFT-CDO-BUSYSTATUS:OOF")


def test_categories(serializer):
    event = CalEvent(
        uid="cat@test.com",
        title="Categorized",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        categories=["MEETING", "PROJECT"],
    )
    output = serializer.serialize(event)
    assert _has_line(output, "CATEGORIES:MEETING,PROJECT")


# ==========================================================================
# Encodage TEXT (RFC 5545 §3.3.11)
# ==========================================================================

def test_text_escape_semicolon(serializer):
    event = CalEvent(
        uid="esc@test.com",
        title="Meeting; Planning",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
    )
    output = serializer.serialize(event)
    assert _has_line(output, r"SUMMARY:Meeting\; Planning")


def test_text_escape_comma(serializer):
    event = CalEvent(
        uid="esc@test.com",
        title="A, B",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
    )
    output = serializer.serialize(event)
    assert _has_line(output, r"SUMMARY:A\, B")


def test_text_escape_backslash(serializer):
    event = CalEvent(
        uid="esc@test.com",
        title=r"Path\to\file",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
    )
    output = serializer.serialize(event)
    assert _has_line(output, r"SUMMARY:Path\\to\\file")


def test_text_escape_newline_in_description(serializer):
    event = CalEvent(
        uid="esc@test.com",
        title="Event",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        description="Line 1\nLine 2",
    )
    output = serializer.serialize(event)
    # La newline dans la description doit etre encodee \n (et non pas un vrai CRLF)
    assert r"DESCRIPTION:Line 1\nLine 2" in "\n".join(_unfolded_lines(output))


# ==========================================================================
# Folding (RFC 5545 §3.1 - 75 octets max)
# ==========================================================================

def test_long_line_is_folded(serializer):
    long_title = "A" * 80  # SUMMARY: + 80 chars = 88 octets, doit etre foldee
    event = CalEvent(
        uid="fold@test.com",
        title=long_title,
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
    )
    output = serializer.serialize(event)
    raw_lines = output.split("\r\n")
    for line in raw_lines:
        assert len(line.encode("utf-8")) <= 75, f"Ligne trop longue ({len(line.encode())} octets) : {line!r}"


def test_folded_line_continuation_starts_with_space(serializer):
    long_title = "B" * 80
    event = CalEvent(
        uid="fold@test.com",
        title=long_title,
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
    )
    output = serializer.serialize(event)
    raw_lines = output.split("\r\n")
    # La premiere continuation doit commencer par un espace
    summary_idx = next(i for i, l in enumerate(raw_lines) if l.startswith("SUMMARY:"))
    assert raw_lines[summary_idx + 1].startswith(" ")


# ==========================================================================
# Evenement "all-day" (DATE value type)
# ==========================================================================

def test_allday_uses_date_format(serializer):
    event = CalEvent(
        uid="allday@test.com",
        title="Birthday",
        date_start=datetime(2024, 6, 15, tzinfo=timezone.utc),
        date_end=datetime(2024, 6, 16, tzinfo=timezone.utc),
        all_day=True,
    )
    output = serializer.serialize(event)
    assert _has_line(output, "DTSTART;VALUE=DATE:20240615")
    assert _has_line(output, "DTEND;VALUE=DATE:20240616")


@pytest.mark.parametrize(
    "start, end, dtend",
    [
        # Exclusive end
        (datetime(2026, 11, 26), datetime(2026, 12, 2), "20261202"),
        # Last day included
        (datetime(2037, 7, 14), datetime(2037, 7, 14, 23, 59, 59), "20370715"),
        (datetime(2037, 7, 14), datetime(2037, 7, 15, 23, 59), "20370716"),
        # Never the day of DTSTART
        (datetime(2037, 7, 14), datetime(2037, 7, 14, 17), "20370715"),
        # Midnight in the time zone of the client: Paris, New York
        (datetime(2026, 11, 25, 23), datetime(2026, 11, 27, 23), "20261127"),
        (datetime(2026, 11, 26, 5), datetime(2026, 11, 28, 5), "20261128"),
    ],
)
def test_allday_dtend_after_last_day(serializer, start, end, dtend):
    event = CalEvent(
        uid="allday@test.com",
        title="Holiday",
        date_start=start.replace(tzinfo=timezone.utc),
        date_end=end.replace(tzinfo=timezone.utc),
        all_day=True,
    )
    assert _has_line(serializer.serialize(event), f"DTEND;VALUE=DATE:{dtend}")


def test_allday_no_dtend_after_the_last_date(serializer):
    event = CalEvent(
        uid="allday@test.com",
        title="Holiday",
        date_start=datetime(9999, 12, 31, tzinfo=timezone.utc),
        date_end=datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc),
        all_day=True,
    )
    output = serializer.serialize(event)
    assert _has_line(output, "DTSTART;VALUE=DATE:99991231")
    assert "DTEND" not in output


# ==========================================================================
# Datetime avec TZID
# ==========================================================================

def test_tzid_datetime(serializer):
    event = CalEvent(
        uid="tz@test.com",
        title="Paris Meeting",
        date_start=datetime(2024, 3, 15, 9, 0, 0, tzinfo=ZoneInfo("Europe/Paris")),
        date_end=datetime(2024, 3, 15, 10, 0, 0, tzinfo=ZoneInfo("Europe/Paris")),
        timezone="Europe/Paris",
    )
    output = serializer.serialize(event)
    assert _has_line(output, "DTSTART;TZID=Europe/Paris:20240315T090000")
    assert _has_line(output, "DTEND;TZID=Europe/Paris:20240315T100000")


@pytest.mark.parametrize("component_type, end", [(ComponentType.EVENT, "DTEND"), (ComponentType.TASK, "DUE")])
def test_dates_in_utc_whatever_the_timezone(serializer, component_type, end):
    event = CalEvent(
        uid="tz@test.com",
        title="Paris Meeting",
        date_start=datetime(2024, 3, 15, 8, 0, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 3, 15, 9, 0, 0, tzinfo=timezone.utc),
        timezone="Europe/Paris",
        component_type=component_type,
    )
    for output in (serializer.serialize(event), CalEventsSerializerIcal(serializer).build_imip([event], "REQUEST")):
        assert _has_line(output, "DTSTART:20240315T080000Z")
        assert _has_line(output, f"{end}:20240315T090000Z")
        assert "VTIMEZONE" not in output


# ==========================================================================
# ORGANIZER
# ==========================================================================

def test_organizer_email_only(serializer):
    event = CalEvent(
        uid="org@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        organizer=CalOrganizer(email="boss@example.com"),
    )
    output = serializer.serialize(event)
    assert _has_line(output, "ORGANIZER:mailto:boss@example.com")


def test_organizer_with_cn(serializer):
    event = CalEvent(
        uid="org@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        organizer=CalOrganizer(email="boss@example.com", name="John Smith"),
    )
    output = serializer.serialize(event)
    lines = _unfolded_lines(output)
    # RFC 5545 §3.2 : les valeurs de parametres contenant des espaces sont quotees
    assert any("ORGANIZER" in ln and 'CN="John Smith"' in ln and "mailto:boss@example.com" in ln for ln in lines)


# ==========================================================================
# VTODO
# ==========================================================================

def test_vtodo_begin_vtodo(serializer):
    event = CalEvent(
        uid="task@test.com", title="My Task",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        component_type=ComponentType.TASK,
    )
    output = serializer.serialize(event)
    assert "BEGIN:VTODO" in output
    assert "BEGIN:VEVENT" not in output


def test_vtodo_uses_due_not_dtend(serializer):
    event = CalEvent(
        uid="task@test.com", title="My Task",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        component_type=ComponentType.TASK,
    )
    lines = _unfolded_lines(serializer.serialize(event))
    assert any(ln.startswith("DUE:") for ln in lines)
    assert not any(ln.startswith("DTEND:") for ln in lines)


@pytest.mark.parametrize(
    ("fields", "dtstart_written"),
    [
        ({}, False),
        ({"all_day": True}, False),
        # The trigger of a reminder is relative to DTSTART, and a rule starts on it
        ({"reminders": [CalReminder(method=ReminderMethod.POPUP, minutes_before=10)]}, True),
        ({"recurrence_rule": CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY)}, True),
        ({"recurrence_id": datetime(2026, 1, 31, tzinfo=timezone.utc)}, True),
    ],
)
def test_vtodo_due_at_its_start(serializer, fields, dtstart_written):
    due = datetime(2026, 1, 31, tzinfo=timezone.utc)
    task = CalEvent(
        uid="task@test.com", title="My Task", date_start=due, date_end=due, component_type=ComponentType.TASK, **fields
    )
    lines = _unfolded_lines(serializer.serialize(task))
    assert any(line.startswith("DUE") for line in lines)
    assert any(line.startswith("DTSTART") for line in lines) == dtstart_written


def test_vtodo_status_needs_action(serializer):
    event = CalEvent(
        uid="task@test.com", title="My Task",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        component_type=ComponentType.TASK,
        status=EventStatus.NEEDS_ACTION,
    )
    assert _has_line(serializer.serialize(event), "STATUS:NEEDS-ACTION")


def test_vtodo_status_completed(serializer):
    event = CalEvent(
        uid="task@test.com", title="Done Task",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        component_type=ComponentType.TASK,
        status=EventStatus.COMPLETED,
    )
    assert _has_line(serializer.serialize(event), "STATUS:COMPLETED")


def test_vtodo_percent_complete(serializer):
    event = CalEvent(
        uid="task@test.com", title="Partial Task",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        component_type=ComponentType.TASK,
        percent_complete=75,
    )
    assert _has_line(serializer.serialize(event), "PERCENT-COMPLETE:75")


def test_vtodo_percent_complete_absent_when_none(serializer):
    event = CalEvent(
        uid="task@test.com", title="Task",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        component_type=ComponentType.TASK,
    )
    lines = _unfolded_lines(serializer.serialize(event))
    assert not any(ln.startswith("PERCENT-COMPLETE") for ln in lines)


def test_vtodo_completed_at(serializer):
    event = CalEvent(
        uid="task@test.com", title="Done Task",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        component_type=ComponentType.TASK,
        completed_at=datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
    )
    lines = _unfolded_lines(serializer.serialize(event))
    assert any(ln.startswith("COMPLETED:") for ln in lines)


# ==========================================================================
# ATTENDEE
# ==========================================================================

def test_attendee_basic(serializer):
    event = CalEvent(
        uid="att@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        attendees=[CalAttendee(email="alice@example.com", rsvp=True)],
    )
    output = serializer.serialize(event)
    lines = _unfolded_lines(output)
    assert any("ATTENDEE" in ln and "mailto:alice@example.com" in ln and "RSVP=TRUE" in ln for ln in lines)


def test_attendee_role_and_status(serializer):
    event = CalEvent(
        uid="att@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        attendees=[CalAttendee(
            email="bob@example.com",
            role=AttendeeRole.OPTIONAL,
            status=AttendeeStatus.ACCEPTED,
        )],
    )
    output = serializer.serialize(event)
    lines = _unfolded_lines(output)
    attendee_line = next(ln for ln in lines if "ATTENDEE" in ln and "mailto:bob@example.com" in ln)
    assert "ROLE=OPT-PARTICIPANT" in attendee_line
    assert "PARTSTAT=ACCEPTED" in attendee_line


# ==========================================================================
# RRULE
# ==========================================================================

def test_rrule_weekly_with_count(serializer):
    rule = CalRecurrenceRule(
        frequency=RecurrenceFrequency.WEEKLY,
        by_day=["MO", "WE"],
        count=5,
    )
    event = CalEvent(
        uid="rrule@test.com",
        title="Recurring",
        date_start=datetime(2024, 1, 1, 9, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc),
        recurrence_rule=rule,
    )
    output = serializer.serialize(event)
    lines = _unfolded_lines(output)
    rrule_line = next(ln for ln in lines if ln.startswith("RRULE:"))
    assert "FREQ=WEEKLY" in rrule_line
    assert "BYDAY=MO,WE" in rrule_line
    assert "COUNT=5" in rrule_line


def test_rrule_monthly_with_until(serializer):
    rule = CalRecurrenceRule(
        frequency=RecurrenceFrequency.MONTHLY,
        by_month_day=[1],
        until=datetime(2024, 12, 31, 23, 59, 59, tzinfo=timezone.utc),
    )
    event = CalEvent(
        uid="rrule@test.com",
        title="Monthly",
        date_start=datetime(2024, 1, 1, 9, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc),
        recurrence_rule=rule,
    )
    output = serializer.serialize(event)
    lines = _unfolded_lines(output)
    rrule_line = next(ln for ln in lines if ln.startswith("RRULE:"))
    assert "FREQ=MONTHLY" in rrule_line
    assert "BYMONTHDAY=1" in rrule_line
    assert "UNTIL=20241231T235959Z" in rrule_line


@pytest.mark.parametrize("component_type", [ComponentType.EVENT, ComponentType.TASK])
def test_rrule_until_date_for_all_day(serializer, component_type):
    event = CalEvent(
        uid="rrule@test.com",
        title="Vacation",
        component_type=component_type,
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 2, tzinfo=timezone.utc),
        all_day=True,
        recurrence_rule=CalRecurrenceRule(
            frequency=RecurrenceFrequency.DAILY, until=datetime(2024, 1, 9, 23, 59, 59, tzinfo=timezone.utc)
        ),
    )
    assert _has_line(serializer.serialize(event), "RRULE:FREQ=DAILY;UNTIL=20240109")


@pytest.mark.parametrize(
    "all_day, hour, lines",
    [
        (True, 0, {"RDATE;VALUE=DATE:20240120", "EXDATE;VALUE=DATE:20240103", "EXDATE:20240104T230000Z"}),
        (False, 9, {"RDATE:20240120T090000Z", "EXDATE:20240103T090000Z", "EXDATE:20240104T230000Z"}),
    ],
)
@pytest.mark.parametrize("component_type", [ComponentType.EVENT, ComponentType.TASK])
def test_rdate_and_exdate_of_the_type_of_dtstart(serializer, component_type, all_day, hour, lines):
    start = datetime(2024, 1, 1, hour, tzinfo=timezone.utc)
    event = CalEvent(
        uid="rrule@test.com",
        title="Vacation",
        component_type=component_type,
        date_start=start,
        date_end=start + timedelta(days=1),
        all_day=all_day,
        recurrence_rule=CalRecurrenceRule(
            frequency=RecurrenceFrequency.DAILY, additional_dates=[start + timedelta(days=19)]
        ),
        # The last one, a local midnight, is not the slot of an occurrence: its date would exclude the 4th
        recurrence_exceptions=[start + timedelta(days=2), datetime(2024, 1, 4, 23, tzinfo=timezone.utc)],
    )
    output = serializer.serialize(event)
    assert {line for line in _unfolded_lines(output) if line.startswith(("RDATE", "EXDATE"))} == lines


# ==========================================================================
# VALARM
# ==========================================================================

def test_valarm_display(serializer):
    event = CalEvent(
        uid="alarm@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, 9, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc),
        reminders=[CalReminder(method=ReminderMethod.POPUP, minutes_before=15)],
    )
    output = serializer.serialize(event)
    assert _has_line(output, "BEGIN:VALARM")
    assert _has_line(output, "ACTION:DISPLAY")
    assert _has_line(output, "TRIGGER:-PT15M")
    assert _has_line(output, "END:VALARM")


def test_valarm_none_written_as_read(serializer):
    reminder = CalReminder(
        method=ReminderMethod.NONE, minutes_before=0, trigger_at=datetime(1976, 4, 1, 0, 55, 45, tzinfo=timezone.utc)
    )
    event = CalEvent(
        uid="alarm@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, 9, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc),
        reminders=[reminder],
    )
    output = serializer.serialize(event)
    assert _has_line(output, "ACTION:NONE")
    assert _has_line(output, "TRIGGER;VALUE=DATE-TIME:19760401T005545Z")
    assert "DESCRIPTION" not in output


def test_email_and_cutype_parameters_written_as_read(serializer):
    event = CalEvent(
        uid="params@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, 9, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc),
        organizer=CalOrganizer(email="dude@example.org", email_param="dude@example.org"),
        attendees=[
            CalAttendee(email="bob@example.org", email_param="bob@example.org", cutype_explicit=True),
            CalAttendee(email="carol@example.org"),
        ],
    )
    lines = _unfolded_lines(serializer.serialize(event))
    organizer = next(line for line in lines if line.startswith("ORGANIZER"))
    attendees = [line for line in lines if line.startswith("ATTENDEE")]
    assert "EMAIL=dude@example.org" in organizer
    assert "CUTYPE=INDIVIDUAL" in attendees[0] and "EMAIL=bob@example.org" in attendees[0]
    assert "CUTYPE" not in attendees[1] and "EMAIL" not in attendees[1]


def test_valarm_email(serializer):
    # ACTION=EMAIL needs at least one ATTENDEE (RFC 5545 §3.6.6).
    event = CalEvent(
        uid="alarm@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, 9, 0, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc),
        attendees=[CalAttendee(email="bob@example.com")],
        reminders=[CalReminder(method=ReminderMethod.EMAIL, minutes_before=30)],
    )
    output = serializer.serialize(event)
    assert _has_line(output, "ACTION:EMAIL")
    assert _has_line(output, "TRIGGER:-PT30M")


# ==========================================================================
# ATTACH
# ==========================================================================

def test_attach_uri(serializer):
    event = CalEvent(
        uid="attach@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        attachments=[CalAttachment(
            url="https://example.com/doc.pdf",
            mime_type="application/pdf",
        )],
    )
    output = serializer.serialize(event)
    assert _has_line(output, "ATTACH;FMTTYPE=application/pdf:https://example.com/doc.pdf")


def test_attach_uri_not_escaped(serializer):
    """A URI is written as it is (RFC 5545 section 3.3.13): an escaped comma would break the link of a map."""
    url = "https://www.google.fr/maps/@45.71,4.76,4018m/data=!3m1?entry=ttu&g_ep=Eg%3D%3D"
    event = CalEvent(
        uid="attach@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        attachments=[CalAttachment(url=url)],
    )
    assert _has_line(serializer.serialize(event), f"ATTACH:{url}")


def test_attach_binary(serializer):
    event = CalEvent(
        uid="attach@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        attachments=[CalAttachment(data=b"hello", mime_type="text/plain")],
    )
    output = serializer.serialize(event)
    lines = _unfolded_lines(output)
    # icalendar trie les params alphabetiquement - on verifie chaque param independamment
    assert any("ATTACH" in ln and "ENCODING=BASE64" in ln and "VALUE=BINARY" in ln and "FMTTYPE=text/plain" in ln for ln in lines)


# ==========================================================================
# CalEventsSerializerIcal - body components
# ==========================================================================

def test_events_serializer_dispatches_vtodo_and_vevent():
    s = CalEventsSerializerIcal(CalEventSerializerIcal())
    event = CalEvent(
        uid="e@e.com", title="E",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 1, 1, tzinfo=timezone.utc),
    )
    task = CalEvent(
        uid="t@t.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        component_type=ComponentType.TASK,
    )
    components = s.serialize([event, task])
    assert [c.name for c in components] == ["VEVENT", "VTODO"]


def _series_and_occurrence(component_type, all_day, occurrence_all_day):
    start = datetime(2026, 11, 2, 0 if all_day else 9, tzinfo=timezone.utc)
    deleted, modified = start + timedelta(days=1), start + timedelta(days=2)
    master = CalEvent(
        uid="serie@e.com",
        title="Series",
        component_type=component_type,
        date_start=start,
        date_end=start + timedelta(days=1),
        all_day=all_day,
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY),
        recurrence_exceptions=[deleted, modified],
    )
    # As stored, with the exceptions of its series
    occurrence = dataclasses.replace(master, all_day=occurrence_all_day, recurrence_id=modified, recurrence_rule=None)
    return master, occurrence


def _lines(component, name):
    lines = _unfolded_lines(component.to_ical().decode("utf-8"))
    return [line for line in lines if line.startswith(name)]


@pytest.mark.parametrize("component_type", [ComponentType.EVENT, ComponentType.TASK])
def test_events_serializer_no_exdate_for_a_detached_occurrence(component_type):
    master, occurrence = _series_and_occurrence(component_type, all_day=False, occurrence_all_day=False)
    # Another series with the same slots, without detached occurrence
    other = dataclasses.replace(master, uid="other@e.com")
    s = CalEventsSerializerIcal(CalEventSerializerIcal())
    exdates = [_lines(component, "EXDATE") for component in s.serialize([master, occurrence, other])]
    deleted, modified = "EXDATE:20261103T090000Z", "EXDATE:20261104T090000Z"
    assert exdates == [[deleted], [], [deleted, modified]]
    assert len(master.recurrence_exceptions) == 2


@pytest.mark.parametrize("component_type", [ComponentType.EVENT, ComponentType.TASK])
@pytest.mark.parametrize(
    "all_day, occurrence_all_day, line",
    [
        (False, True, "RECURRENCE-ID:20261104T090000Z"),
        (True, False, "RECURRENCE-ID;VALUE=DATE:20261104"),
        (False, False, "RECURRENCE-ID:20261104T090000Z"),
        (True, True, "RECURRENCE-ID;VALUE=DATE:20261104"),
    ],
)
def test_events_serializer_recurrence_id_of_the_type_of_the_series(component_type, all_day, occurrence_all_day, line):
    master, occurrence = _series_and_occurrence(component_type, all_day, occurrence_all_day)
    # The master is found wherever it is in the list
    components = CalEventsSerializerIcal(CalEventSerializerIcal()).serialize([occurrence, master])
    assert [_lines(component, "RECURRENCE-ID") for component in components] == [[line], []]


@pytest.mark.parametrize(
    "series_all_day, line",
    [(None, "RECURRENCE-ID;VALUE=DATE:20261104"), (False, "RECURRENCE-ID:20261104T090000Z")],
)
def test_events_serializer_occurrence_without_its_series(series_all_day, line):
    _, occurrence = _series_and_occurrence(ComponentType.EVENT, all_day=False, occurrence_all_day=True)
    serializer = CalEventsSerializerIcal(CalEventSerializerIcal(), series_all_day=series_all_day)
    [component] = serializer.serialize([occurrence])
    assert _lines(component, "RECURRENCE-ID") == [line]
    assert _lines(component, "EXDATE") == []


def test_events_serializer_empty_list():
    s = CalEventsSerializerIcal(CalEventSerializerIcal())
    assert s.serialize([]) == []


# ==========================================================================
# PRIORITY (RFC 5545 §3.8.1.9)
# ==========================================================================

def test_priority_emitted_when_set(serializer, minimal_event):
    minimal_event.priority = 5
    assert _has_line(serializer.serialize(minimal_event), "PRIORITY:5")


def test_priority_omitted_when_undefined(serializer, minimal_event):
    # priority=0 means undefined per RFC 5545 §3.8.1.9 - must not be emitted.
    assert "PRIORITY" not in serializer.serialize(minimal_event)


def test_priority_clamped_to_rfc_range(serializer, minimal_event):
    minimal_event.priority = 42
    assert _has_line(serializer.serialize(minimal_event), "PRIORITY:9")


# ==========================================================================
# VALARM (RFC 5545 §3.6.6)
# ==========================================================================

def _event_with_reminder(method, *, attendees=(), organizer=None, title="Standup"):
    return CalEvent(
        uid="alarm-test@e.com", title=title,
        date_start=datetime(2024, 3, 15, 9, tzinfo=timezone.utc),
        date_end=datetime(2024, 3, 15, 10, tzinfo=timezone.utc),
        attendees=list(attendees), organizer=organizer,
        reminders=[CalReminder(method=method, minutes_before=15)],
    )


def test_valarm_email_includes_summary_and_attendee(serializer):
    event = _event_with_reminder(ReminderMethod.EMAIL, attendees=[CalAttendee(email="bob@example.com")])
    lines = _unfolded_lines(serializer.serialize(event))
    assert "ACTION:EMAIL" in lines
    assert "SUMMARY:Standup" in lines[lines.index("BEGIN:VALARM"):]
    assert any(ln.startswith("ATTENDEE") and "bob@example.com" in ln for ln in lines)


def test_valarm_email_falls_back_to_organizer(serializer):
    event = _event_with_reminder(ReminderMethod.EMAIL, organizer=CalOrganizer(email="alice@example.com"))
    lines = _unfolded_lines(serializer.serialize(event))
    assert "ACTION:EMAIL" in lines
    assert any(ln.startswith("ATTENDEE") and "alice@example.com" in ln for ln in lines)


def test_valarm_email_downgrades_to_display_without_recipients(serializer):
    output = serializer.serialize(_event_with_reminder(ReminderMethod.EMAIL))
    assert _has_line(output, "ACTION:DISPLAY")
    # SUMMARY appears once at VEVENT level; the (downgraded) VALARM must not add a second one.
    assert output.count("SUMMARY:") == 1


def test_valarm_display_description_uses_event_title(serializer):
    lines = _unfolded_lines(serializer.serialize(_event_with_reminder(ReminderMethod.POPUP)))
    assert "DESCRIPTION:Standup" in lines[lines.index("BEGIN:VALARM"):]


# ========== Tests for extra_properties ==========


def test_extra_properties(serializer, minimal_event):
    minimal_event.extra_properties = {
        "X-ALT-DESC;FMTTYPE=text/html": "<p>a\\, b</p>",
        "X-MS-OLK-ORIGINALSTART;TZID=Europe/Paris": "20240315T100000",
        "X-NOT-VALID;A": "v",
        "X-LINE": "a\r\nX-INJECTED:b",
        "X-BAD\r\nX-INJECTED": "v",
        "ORGANIZER": "mailto:boss@example.org",
        "GEO": "48.85;2.35",
    }
    output = serializer.serialize(minimal_event)
    assert _has_line(output, "X-ALT-DESC;FMTTYPE=text/html:<p>a\\, b</p>")
    assert _has_line(output, "X-MS-OLK-ORIGINALSTART:20240315T100000")
    for left_out in ("X-NOT-VALID", "X-LINE", "X-INJECTED", "boss@example.org", "GEO"):
        assert left_out not in output


def test_extra_properties_unfiltered(serializer, minimal_event, monkeypatch):
    monkeypatch.setattr("app.module.calendar.serializer.CalEventSerializerIcal.EXTRA_PROPERTIES_PREFIXES", None)
    minimal_event.extra_properties = {"GEO": "48.85;2.35", "organizer": "mailto:boss@example.org", "begin": "VEVENT"}
    output = serializer.serialize(minimal_event)
    assert _has_line(output, "GEO:48.85;2.35")
    assert "boss@example.org" not in output
    assert output.count("BEGIN:VEVENT") == 1


def test_extra_properties_outlook_status(serializer):
    ics = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//Test//EN\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:status@test.com\r\n"
        "DTSTART:20240315T090000Z\r\n"
        "DTEND:20240315T100000Z\r\n"
        "X-MICROSOFT-CDO-BUSYSTATUS:TENTATIVE\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    event = CalEventDeserializerIcal().deserialize(ics)
    event.show_as = ShowAs.OUT_OF_OFFICE
    output = serializer.serialize(event)
    assert _has_line(output, "X-MICROSOFT-CDO-BUSYSTATUS:OOF")
    assert "TENTATIVE" not in output


def test_extra_property_uri(serializer):
    line = 'X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-TITLE="Home":geo:48.85,2.35'
    ics = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//Test//EN\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:uri@test.com\r\n"
        "DTSTART:20240315T090000Z\r\n"
        "DTEND:20240315T100000Z\r\n"
        f"{line}\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    assert _has_line(serializer.serialize(CalEventDeserializerIcal().deserialize(ics)), line)


def test_schedule_agent(serializer):
    event = CalEvent(
        uid="agent@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        organizer=CalOrganizer(email="boss@example.com", schedule_agent=ScheduleAgent.CLIENT),
        attendees=[
            CalAttendee(email="bob@example.com", schedule_agent=ScheduleAgent.NONE),
            CalAttendee(email="carol@example.com"),
        ],
    )
    output = serializer.serialize(event)
    assert _has_line(output, "ORGANIZER;SCHEDULE-AGENT=CLIENT:mailto:boss@example.com")
    attendees = [line for line in _unfolded_lines(output) if line.startswith("ATTENDEE")]
    assert "SCHEDULE-AGENT=NONE" in attendees[0]
    # The default is not written
    assert "SCHEDULE-AGENT" not in attendees[1]


def test_alarm_properties_written(serializer):
    reminder = CalReminder(
        method=ReminderMethod.POPUP,
        minutes_before=15,
        extra_properties={"UID": "alarm-1", "ACKNOWLEDGED": "20240101T084600Z", "TRIGGER": "-PT1M"},
    )
    event = CalEvent(
        uid="alarm@test.com",
        title="Meeting",
        date_start=datetime(2024, 1, 1, 9, tzinfo=timezone.utc),
        date_end=datetime(2024, 1, 1, 10, tzinfo=timezone.utc),
        reminders=[reminder],
    )
    output = serializer.serialize(event)
    assert _has_line(output, "UID:alarm-1")
    assert _has_line(output, "ACKNOWLEDGED:20240101T084600Z")
    # A property the reminder holds is written from it, once
    assert [line for line in _unfolded_lines(output) if line.startswith("TRIGGER")] == ["TRIGGER:-PT15M"]


def _proposed_event():
    return CalEvent(
        uid="proposed@test.com",
        title="Meeting",
        date_start=datetime(2026, 12, 13, 16, 30, tzinfo=timezone.utc),
        date_end=datetime(2026, 12, 13, 17, 30, tzinfo=timezone.utc),
        organizer=CalOrganizer(email="alice@example.org"),
        attendees=[
            CalAttendee(
                email="bob@example.org", proposed_date_start=datetime(2026, 12, 13, 17, 30, tzinfo=timezone.utc)
            ),
            CalAttendee(email="carol@example.org"),
        ],
    )


def test_format_attendee_proposed_new_time(serializer):
    lines = _unfolded_lines(serializer.serialize(_proposed_event()))
    attendees = [line for line in lines if line.startswith("ATTENDEE")]
    assert 'TO-ALL-PROPOSED-NEW-TIME="DTSTART:20261213T173000Z;STATUS:;"' in attendees[0]
    assert "TO-ALL-PROPOSED-NEW-TIME" not in attendees[1]


def test_build_imip_without_proposals(serializer):
    message = CalEventsSerializerIcal(serializer).build_imip([_proposed_event()], "REQUEST")
    assert "TO-ALL-PROPOSED-NEW-TIME" not in message
