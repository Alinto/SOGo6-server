"""Unit tests for CalCalendarSerializerDavProps."""

from app.dav.serializer.CalCalendarSerializerDavProps import CalCalendarSerializerDavProps
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.enums.CalendarShareLevel import CalendarShareLevel
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal

PRIVILEGES = DavName(namespace="DAV:", name="current-user-privilege-set")
TRANSP = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-calendar-transp")
READ = (
    DavPrivilege(name=DavName(namespace="DAV:", name="read")),
    DavPrivilege(name=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="read-free-busy")),
)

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
            DavName(namespace="DAV:", name="displayname"): DavText(value="Work"),
            DavName(namespace="http://calendarserver.org/ns/", name="getctag"): DavText(value="7"),
            DavName(
                namespace="urn:ietf:params:xml:ns:caldav", name="supported-calendar-component-set"
            ): DavComponentSet(components=(DavComponent.VEVENT, DavComponent.VTODO)),
            DavName(namespace="http://apple.com/ns/ical/", name="calendar-color"): DavText(value="#3a87ad"),
            DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-description"): DavText(value="Team"),
            DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-timezone"): DavText(
                value=CalCalendarTimezoneSerializerIcal().serialize(calendar)
            ),
            TRANSP: DavScheduleTransp(opaque=True),
            DavName(namespace="urn:ietf:params:xml:ns:caldav", name="max-resource-size"): DavText(value="1048576"),
            PRIVILEGES: DavPrivilegeSet(privileges=READ),
        }
    )


def test_serialize_without_color_and_description():
    properties = _serializer.serialize(CalCalendar(user_uid="alice@example.org", name="Work")).values
    assert DavName(namespace="http://apple.com/ns/ical/", name="calendar-color") not in properties
    assert DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-description") not in properties


def test_serialize_order():
    order = DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")
    assert order not in _serializer.serialize(CalCalendar(user_uid="alice@example.org", name="Work")).values
    properties = _serializer.serialize(CalCalendar(user_uid="alice@example.org", name="Work", display_order=2)).values
    assert properties[order] == DavText(value="2")


def test_serialize_privileges():
    calendar = CalCalendar(user_uid="alice@example.org", name="Work", permissions=CalendarPermissions.owner())
    writes = tuple(
        DavPrivilege(name=DavName(namespace="DAV:", name=name))
        for name in ("write", "write-properties", "write-content", "bind", "unbind")
    )
    assert _serializer.serialize(calendar).values[PRIVILEGES] == DavPrivilegeSet(privileges=READ + writes)


def test_serialize_transparent():
    calendar = CalCalendar(user_uid="alice@example.org", name="Work", include_in_freebusy=False)
    assert _serializer.serialize(calendar).values[TRANSP] == DavScheduleTransp(opaque=False)


# ========== Tests for the privileges of a shared calendar ==========


def _shared(subscribed, level, can_create=False, can_delete=False):
    permissions = CalendarPermissions(
        public_level=level,
        confidential_level=CalendarShareLevel.NONE,
        private_level=CalendarShareLevel.NONE,
        can_create=can_create,
        can_delete=can_delete,
    )
    return CalCalendar(user_uid="bob@example.org", name="Team", permissions=permissions, subscribed=subscribed)


def _privileges(*names):
    return READ + tuple(DavPrivilege(name=DavName(namespace="DAV:", name=name)) for name in names)


def test_serialize_subscribed_calendar_written_names_itself():
    calendar = _shared(subscribed=True, level=CalendarShareLevel.MODIFY)
    assert _serializer.serialize(calendar).values[PRIVILEGES] == DavPrivilegeSet(
        privileges=_privileges("write-properties", "write-content")
    )


def test_serialize_subscribed_calendar_written_whole():
    calendar = _shared(subscribed=True, level=CalendarShareLevel.MODIFY, can_create=True, can_delete=True)
    assert _serializer.serialize(calendar).values[PRIVILEGES] == DavPrivilegeSet(
        privileges=_privileges("write", "write-properties", "write-content", "bind", "unbind")
    )


def test_serialize_subscribed_calendar_read_only_stays_so():
    calendar = _shared(subscribed=True, level=CalendarShareLevel.VIEW_ALL)
    assert _serializer.serialize(calendar).values[PRIVILEGES] == DavPrivilegeSet(privileges=READ)


def test_serialize_calendar_not_subscribed_does_not_name_itself():
    calendar = _shared(subscribed=False, level=CalendarShareLevel.MODIFY)
    assert _serializer.serialize(calendar).values[PRIVILEGES] == DavPrivilegeSet(
        privileges=_privileges("write-content")
    )
