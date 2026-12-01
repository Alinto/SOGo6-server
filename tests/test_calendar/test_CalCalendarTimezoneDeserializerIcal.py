"""Unit tests for CalCalendarTimezoneDeserializerIcal - the name read in the VCALENDAR of a time zone."""

from datetime import datetime, timezone

import pytest

from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.serializer.CalCalendarTimezoneDeserializerIcal import CalCalendarTimezoneDeserializerIcal
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.utils import errors as err
from app.utils.exceptions import RequestException

STANDARD = "BEGIN:STANDARD\r\nDTSTART:20001026T020000\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\nEND:STANDARD\r\n"
DAYLIGHT = STANDARD.replace("STANDARD", "DAYLIGHT")
NAME = "TZID:Europe/Paris\r\n"


def _deserialize(text):
    return CalCalendarTimezoneDeserializerIcal().deserialize(text)


def _component(name, content):
    return f"BEGIN:{name}\r\n{content}END:{name}\r\n"


def _calendar(timezone_content):
    return _component("VCALENDAR", "VERSION:2.0\r\n" + _component("VTIMEZONE", timezone_content))


# ========== Tests for deserialize ==========


def test_reads_serializer():
    calendar = CalCalendar(user_uid="u@example.com", name="Work", timezone="America/New_York")
    assert _deserialize(CalCalendarTimezoneSerializerIcal().serialize(calendar)) == "America/New_York"


@pytest.mark.parametrize("name", ["Europe/Paris", "Romance Standard Time", "/mozilla.org/20050126_1/Europe/Paris"])
def test_name_as_received(name):
    assert _deserialize(_calendar(f"TZID:{name}\r\n{STANDARD}{DAYLIGHT}")) == name


def test_one_rule():
    assert _deserialize(_calendar(NAME + DAYLIGHT)) == "Europe/Paris"


def test_unix_folded_and_lower_case_lines():
    text = _calendar(NAME.replace("/", "\r\n /") + STANDARD).replace("\r\n", "\n").lower()
    assert _deserialize(text) == "europe/paris"


def test_other_component_ignored():
    event = _component("VEVENT", "TZID:x\r\n" + _component("VTIMEZONE", "TZID:y\r\n") + _component("STANDARD", ""))
    text = _calendar(NAME + STANDARD + _component("X-RULE", ""))
    text = text.replace("END:VCALENDAR", event + "END:VCALENDAR")
    assert _deserialize(text) == "Europe/Paris"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not a calendar",
        _component("VCALENDAR", ""),
        _component("VTIMEZONE", NAME + STANDARD),
        _component("VCALENDAR", _component("VEVENT", _component("VTIMEZONE", NAME + STANDARD))),
        _component("VCALENDAR", _component("VTIMEZONE", NAME + STANDARD) + _component("VTIMEZONE", STANDARD)),
        _calendar(NAME + STANDARD) + _component("VCALENDAR", ""),
        _calendar(NAME + STANDARD) + _component("VTIMEZONE", ""),
        _calendar(STANDARD),
        _calendar("TZID:\r\n" + STANDARD),
        _calendar(NAME * 2 + STANDARD),
        _calendar(NAME),
        _calendar(NAME + _component("VALARM", "DTSTART:1\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\n")),
        _calendar(NAME + STANDARD + DAYLIGHT.replace("DTSTART", "X-START")),
        _calendar(NAME + STANDARD.replace("TZOFFSETFROM", "X-FROM")),
        _calendar(NAME + STANDARD.replace("TZOFFSETTO", "X-TO")),
        _calendar(NAME + STANDARD).removesuffix("END:VCALENDAR\r\n"),
        _calendar(NAME + STANDARD).replace("END:VTIMEZONE", "END:VEVENT"),
        _calendar(NAME + STANDARD) + "END:VCALENDAR\r\n",
        _calendar(NAME + STANDARD + "no value\r\n"),
    ],
)
def test_invalid(text):
    with pytest.raises(RequestException) as ex:
        _deserialize(text)
    assert ex.value.error is err.ERROR_CALENDAR_ICS_PARSE_FAILED


def test_time_zone_not_kept():
    assert _deserialize(_calendar("TZID:Not Kept\r\n" + STANDARD + DAYLIGHT)) == "Not Kept"
    event = _component("VEVENT", "UID:1\r\nDTSTART;TZID=Not Kept:20261101T080000\r\n")
    events = CalEventsDeserializerIcal(CalEventDeserializerIcal()).deserialize(_component("VCALENDAR", event))
    assert events[0].date_start == datetime(2026, 11, 1, 8, tzinfo=timezone.utc)
