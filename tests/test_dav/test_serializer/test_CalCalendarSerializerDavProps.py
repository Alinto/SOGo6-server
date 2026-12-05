"""Unit tests for CalCalendarSerializerDavProps."""

import pytest

from app.dav.serializer.CalCalendarSerializerDavProps import CalCalendarSerializerDavProps
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.enums.CalendarShareLevel import CalendarShareLevel

PRIVILEGES = "{DAV:}current-user-privilege-set"
READ = ("{DAV:}read", "{urn:ietf:params:xml:ns:caldav}read-free-busy")

# ========== Tests for serialize ==========


def test_serialize():
    calendar = CalCalendar(
        user_uid="alice@example.org", name="Work", key="k-work", ctag=7, color="#3a87ad", description="Team"
    )
    assert CalCalendarSerializerDavProps().serialize(calendar) == {
        "{DAV:}displayname": "Work",
        "{http://calendarserver.org/ns/}getctag": "7",
        "{urn:ietf:params:xml:ns:caldav}supported-calendar-component-set": DavComponentSet(
            components=("VEVENT", "VTODO")
        ),
        "{http://apple.com/ns/ical/}calendar-color": "#3a87ad",
        "{urn:ietf:params:xml:ns:caldav}calendar-description": "Team",
        "{urn:ietf:params:xml:ns:caldav}max-resource-size": "1048576",
        PRIVILEGES: DavPrivilegeSet(privileges=READ),
    }


def test_serialize_without_color_and_description():
    properties = CalCalendarSerializerDavProps().serialize(CalCalendar(user_uid="alice@example.org", name="Work"))
    assert "{http://apple.com/ns/ical/}calendar-color" not in properties
    assert "{urn:ietf:params:xml:ns:caldav}calendar-description" not in properties


def _permissions(level, can_create, can_delete):
    return CalendarPermissions(
        public_level=CalendarShareLevel.VIEW_ALL,
        confidential_level=CalendarShareLevel.VIEW_ALL,
        private_level=level,
        can_create=can_create,
        can_delete=can_delete,
    )


@pytest.mark.parametrize(
    "permissions, privileges",
    [
        (CalendarPermissions.owner(), ("{DAV:}write-content", "{DAV:}bind", "{DAV:}unbind")),
        # A subscription
        (_permissions(CalendarShareLevel.VIEW_ALL, False, False), ()),
        # Writing the events of one visibility class is writing the content of the calendar
        (_permissions(CalendarShareLevel.MODIFY, True, False), ("{DAV:}write-content", "{DAV:}bind")),
        (_permissions(CalendarShareLevel.MODIFY_IF_ORG, False, True), ("{DAV:}unbind",)),
    ],
)
def test_serialize_privileges(permissions, privileges):
    calendar = CalCalendar(user_uid="alice@example.org", name="Work", permissions=permissions)
    assert CalCalendarSerializerDavProps().serialize(calendar)[PRIVILEGES] == DavPrivilegeSet(
        privileges=READ + privileges
    )
