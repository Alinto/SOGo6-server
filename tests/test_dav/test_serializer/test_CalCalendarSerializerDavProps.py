"""Unit tests for CalCalendarSerializerDavProps."""

from app.dav.serializer.CalCalendarSerializerDavProps import CalCalendarSerializerDavProps
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal

PRIVILEGES = "{DAV:}current-user-privilege-set"
TRANSP = "{urn:ietf:params:xml:ns:caldav}schedule-calendar-transp"
READ = ("{DAV:}read", "{urn:ietf:params:xml:ns:caldav}read-free-busy")

_serializer = CalCalendarSerializerDavProps()

# ========== Tests for serialize ==========


def test_serialize():
    calendar = CalCalendar(
        user_uid="alice@example.org",
        name="Work",
        key="k-work",
        ctag=7,
        color="#3a87ad",
        description="Team",
        timezone="Europe/Paris",
    )
    assert _serializer.serialize(calendar) == DavProps(
        values={
            "{DAV:}displayname": "Work",
            "{http://calendarserver.org/ns/}getctag": "7",
            "{urn:ietf:params:xml:ns:caldav}supported-calendar-component-set": DavComponentSet(
                components=("VEVENT", "VTODO")
            ),
            "{http://apple.com/ns/ical/}calendar-color": "#3a87ad",
            "{urn:ietf:params:xml:ns:caldav}calendar-description": "Team",
            "{urn:ietf:params:xml:ns:caldav}calendar-timezone": CalCalendarTimezoneSerializerIcal().serialize(calendar),
            TRANSP: DavScheduleTransp(opaque=True),
            "{urn:ietf:params:xml:ns:caldav}max-resource-size": "1048576",
            PRIVILEGES: DavPrivilegeSet(privileges=READ),
        }
    )


def test_serialize_without_color_and_description():
    properties = _serializer.serialize(CalCalendar(user_uid="alice@example.org", name="Work")).values
    assert "{http://apple.com/ns/ical/}calendar-color" not in properties
    assert "{urn:ietf:params:xml:ns:caldav}calendar-description" not in properties


def test_serialize_privileges():
    calendar = CalCalendar(user_uid="alice@example.org", name="Work", permissions=CalendarPermissions.owner())
    assert _serializer.serialize(calendar).values[PRIVILEGES] == DavPrivilegeSet(
        privileges=READ + ("{DAV:}write", "{DAV:}write-properties", "{DAV:}write-content", "{DAV:}bind", "{DAV:}unbind")
    )


def test_serialize_transparent():
    calendar = CalCalendar(user_uid="alice@example.org", name="Work", include_in_freebusy=False)
    assert _serializer.serialize(calendar).values[TRANSP] == DavScheduleTransp(opaque=False)
