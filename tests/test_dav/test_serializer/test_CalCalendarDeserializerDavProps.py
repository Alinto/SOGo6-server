"""Unit tests for CalCalendarDeserializerDavProps."""

from dataclasses import replace

import pytest

from app.dav.serializer.CalCalendarDeserializerDavProps import CalCalendarDeserializerDavProps
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.utils import errors as err

DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
COLOR = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")
DESCRIPTION = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-description")
TIMEZONE = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-timezone")
TRANSP = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-calendar-transp")
ORDER = DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")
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
            DISPLAYNAME: DavText(value="Projects"),
            COLOR: DavText(value="#FF2968FF"),
            DESCRIPTION: DavText(value="Projects of the team"),
            TIMEZONE: DavText(value=NEW_YORK),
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
    assert _update({TIMEZONE: DavText(value=NEW_YORK.replace("\r\n", "\n"))}).timezone == "America/New_York"


def test_color_without_alpha():
    assert _update({COLOR: DavText(value="#ff2968")}).color == "#ff2968"


def test_properties_removed():
    updated = _update(removed=(COLOR, DESCRIPTION, TIMEZONE, TRANSP))
    # A calendar without time zone is in UTC, and its objects make its owner busy (RFC 6638 section 9.1)
    assert updated == replace(CALENDAR, color=None, description=None, timezone="UTC", include_in_freebusy=True)


def test_order():
    """Apple Calendar writes the position of the calendar among the ones of the account."""
    assert _update(values={ORDER: DavText(value="1")}) == replace(CALENDAR, display_order=1)
    assert _deserializer.deserialize_with_update(
        replace(CALENDAR, display_order=3), DavProps(values={}, removed=frozenset({ORDER}))
    ).display_order is None


@pytest.mark.parametrize("value", ["first", "-1", "", "\u00b2", "1" * 10])
def test_order_invalid(value):
    with pytest.raises(DavPropertyException) as exc:
        _update(values={ORDER: DavText(value=value)})
    assert exc.value.refused == {ORDER: err.ERROR_DAV_PROPERTY_VALUE_INVALID}


def test_empty_description_removed():
    assert _update({DESCRIPTION: DavText(value="")}).description is None


def test_opaque():
    calendar = replace(CALENDAR, include_in_freebusy=False)
    updated = _deserializer.deserialize_with_update(calendar, DavProps(values={TRANSP: DavScheduleTransp(opaque=True)}))
    assert updated.include_in_freebusy


@pytest.mark.parametrize(
    "values, removed, error",
    [
        # The name of a calendar is required
        ({}, (DISPLAYNAME,), err.ERROR_DAV_PROPERTY_NOT_WRITABLE),
        ({DISPLAYNAME: DavText(value="")}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({DISPLAYNAME: DavText(value="x" * 256)}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({DISPLAYNAME: DavScheduleTransp(opaque=True)}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: DavText(value="red")}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: DavText(value="#FF296")}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: DavText(value="#FF2968F")}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: DavText(value="#GG2968")}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({COLOR: DavText(value=" #FF2968")}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({TIMEZONE: DavText(value="BEGIN:VCALENDAR")}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({TIMEZONE: DavText(value=US_EASTERN)}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        ({TRANSP: DavText(value="opaque")}, (), err.ERROR_DAV_PROPERTY_VALUE_INVALID),
        # A property the calendar does not store, or a protected one
        (
            {DavName(namespace="http://apple.com/ns/ical/", name="refreshrate"): DavText(value="PT1H")},
            (),
            err.ERROR_DAV_PROPERTY_NOT_WRITABLE,
        ),
        (
            {},
            (DavName(namespace="http://calendarserver.org/ns/", name="getctag"),),
            err.ERROR_DAV_PROPERTY_NOT_WRITABLE,
        ),
    ],
)
def test_property_refused(values, removed, error):
    with pytest.raises(DavPropertyException) as ex:
        _update(values, removed)
    assert ex.value.refused == {name: error for name in (*values, *removed)}


def test_every_property_refused_named():
    with pytest.raises(DavPropertyException) as ex:
        _update(
            {COLOR: DavText(value="red"), DISPLAYNAME: DavText(value="Projects"), TIMEZONE: DavText(value=US_EASTERN)}
        )
    assert ex.value.refused == {
        COLOR: err.ERROR_DAV_PROPERTY_VALUE_INVALID,
        TIMEZONE: err.ERROR_DAV_PROPERTY_VALUE_INVALID,
    }


def test_calendar_given_whole():
    assert _deserializer.deserialize_with_update(CALENDAR, replace(CALENDAR, name="Other")).name == "Other"


# ========== Tests for deserialize ==========


def test_deserialize_new_calendar():
    calendar = _deserializer.deserialize(DavProps(values={DISPLAYNAME: DavText(value="Projects")}))
    assert calendar == CalCalendar(user_uid="", name="Projects")
