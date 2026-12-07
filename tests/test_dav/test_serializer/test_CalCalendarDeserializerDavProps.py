"""Unit tests for CalCalendarDeserializerDavProps."""

from dataclasses import replace

import pytest

from app.dav.serializer.CalCalendarDeserializerDavProps import CalCalendarDeserializerDavProps
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.utils import errors as err

DISPLAYNAME = "{DAV:}displayname"
COLOR = "{http://apple.com/ns/ical/}calendar-color"
DESCRIPTION = "{urn:ietf:params:xml:ns:caldav}calendar-description"
TIMEZONE = "{urn:ietf:params:xml:ns:caldav}calendar-timezone"
TRANSP = "{urn:ietf:params:xml:ns:caldav}schedule-calendar-transp"
CALENDAR = CalCalendar(
    user_uid="alice@example.org",
    name="Work",
    key="k-work",
    color="#3A87AD",
    description="Team",
    timezone="Europe/Paris",
)
NEW_YORK = CalCalendarTimezoneSerializerIcal().serialize(replace(CALENDAR, timezone="America/New_York"))
# A time zone of a client, with its rules, whose name is not an IANA one
US_EASTERN = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Example//EN\r\nBEGIN:VTIMEZONE\r\nTZID:US-Eastern\r\n"
    "BEGIN:STANDARD\r\nDTSTART:19671029T020000\r\nTZOFFSETFROM:-0400\r\nTZOFFSETTO:-0500\r\nEND:STANDARD\r\n"
    "END:VTIMEZONE\r\nEND:VCALENDAR\r\n"
)

_deserializer = CalCalendarDeserializerDavProps()


def _update(values=None, removed=()):
    return _deserializer.deserialize_with_update(CALENDAR, DavProps(values=values or {}, removed=frozenset(removed)))


# ========== Tests for deserialize_with_update ==========


def test_properties_set():
    updated = _update(
        {
            DISPLAYNAME: "Projects",
            COLOR: "#FF2968FF",
            DESCRIPTION: "Projects of the team",
            TIMEZONE: NEW_YORK,
            TRANSP: DavScheduleTransp(opaque=False),
        }
    )
    # The alpha of an Apple color is not kept
    assert updated == replace(
        CALENDAR,
        name="Projects",
        color="#FF2968",
        description="Projects of the team",
        timezone="America/New_York",
        include_in_freebusy=False,
    )
    assert CALENDAR.name == "Work"


def test_timezone_with_the_line_endings_of_xml():
    # XML reads the line endings of the VCALENDAR as LF (XML 1.0 section 2.11)
    assert _update({TIMEZONE: NEW_YORK.replace("\r\n", "\n")}).timezone == "America/New_York"


def test_color_without_alpha():
    assert _update({COLOR: "#ff2968"}).color == "#ff2968"


def test_properties_removed():
    updated = _update(removed=(COLOR, DESCRIPTION, TIMEZONE, TRANSP))
    # A calendar without time zone is in UTC, and its objects make its owner busy (RFC 6638 section 9.1)
    assert updated == replace(CALENDAR, color=None, description=None, timezone="UTC", include_in_freebusy=True)


def test_empty_description_removed():
    assert _update({DESCRIPTION: ""}).description is None


def test_opaque():
    calendar = replace(CALENDAR, include_in_freebusy=False)
    updated = _deserializer.deserialize_with_update(calendar, DavProps(values={TRANSP: DavScheduleTransp(opaque=True)}))
    assert updated.include_in_freebusy


@pytest.mark.parametrize(
    "values, removed, error",
    [
        # The name of a calendar is required
        ({}, (DISPLAYNAME,), err.ERROR_DAV_PROPERTY_NOT_WRITABLE),
        ({DISPLAYNAME: ""}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({DISPLAYNAME: "x" * 256}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({DISPLAYNAME: DavScheduleTransp(opaque=True)}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: "red"}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: "#FF296"}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: "#FF2968F"}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: "#GG2968"}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: " #FF2968"}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({TIMEZONE: "BEGIN:VCALENDAR"}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({TIMEZONE: US_EASTERN}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({TRANSP: "opaque"}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        # A property the calendar does not store, or a protected one
        ({"{http://apple.com/ns/ical/}calendar-order": "2"}, (), err.ERROR_DAV_PROPERTY_NOT_WRITABLE),
        ({}, ("{http://calendarserver.org/ns/}getctag",), err.ERROR_DAV_PROPERTY_NOT_WRITABLE),
    ],
)
def test_property_refused(values, removed, error):
    with pytest.raises(DavPropertyException) as ex:
        _update(values, removed)
    assert ex.value.refused == {name: error for name in (*values, *removed)}


def test_every_property_refused_named():
    with pytest.raises(DavPropertyException) as ex:
        _update({COLOR: "red", DISPLAYNAME: "Projects", TIMEZONE: US_EASTERN})
    assert ex.value.refused == {
        COLOR: err.ERROR_DAV_PROPERTY_VALUE_INVALID,
        TIMEZONE: err.ERROR_DAV_PROPERTY_VALUE_INVALID,
    }


def test_calendar_given_whole():
    assert _deserializer.deserialize_with_update(CALENDAR, replace(CALENDAR, name="Other")).name == "Other"


# ========== Tests for deserialize ==========


def test_deserialize_new_calendar():
    calendar = _deserializer.deserialize(DavProps(values={DISPLAYNAME: "Projects"}))
    assert calendar == CalCalendar(user_uid="", name="Projects")
