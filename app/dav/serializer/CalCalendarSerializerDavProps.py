from app.dav.DavConst import DAV_CALENDAR_COMPONENTS
from app.dav.DavTag import DavTag
from app.manager.dav.protocol.DavProtocolConst import (
    APPLE_ICAL_CALENDAR_COLOR,
    CALDAV_CALENDAR_DESCRIPTION,
    CALDAV_MAX_RESOURCE_SIZE,
    CALDAV_READ_FREE_BUSY,
    CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET,
    CALENDARSERVER_GETCTAG,
    DAV_BIND,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_DISPLAYNAME,
    DAV_READ,
    DAV_UNBIND,
    DAV_WRITE_CONTENT,
)
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
from app.module.calendar.CalendarConst import MAX_EVENT_ICS_BYTES
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.enums.CalendarShareLevel import CalendarShareLevel
from app.utils.serializer.Serializer import Serializer


class CalCalendarSerializerDavProps(Serializer[CalCalendar, dict[str, DavPropValue]]):
    """Convert a calendar into the properties of its collection, by name in Clark notation. DavCalendarResource adds
    the path, the privileges defined and the reports served. InterfaceDavCalendar adds the time zone, written by the
    calendar module."""

    def serialize(self, data: CalCalendar) -> dict[str, DavPropValue]:
        """Return the name, the change tag and the components of the calendar, then its color and its
        description when it has them, the size of its objects at most and the privileges of the user."""
        properties: dict[str, DavPropValue] = {
            DAV_DISPLAYNAME: data.name,
            CALENDARSERVER_GETCTAG: DavTag.collection_tag(data.ctag),
            CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET: DavComponentSet(components=DAV_CALENDAR_COMPONENTS),
        }
        if data.color:
            properties[APPLE_ICAL_CALENDAR_COLOR] = data.color
        if data.description:
            properties[CALDAV_CALENDAR_DESCRIPTION] = data.description
        properties[CALDAV_MAX_RESOURCE_SIZE] = str(MAX_EVENT_ICS_BYTES)
        properties[DAV_CURRENT_USER_PRIVILEGE_SET] = CalCalendarSerializerDavProps._privileges(data.permissions)
        return properties

    @staticmethod
    def _privileges(permissions: CalendarPermissions | None) -> DavPrivilegeSet:
        """Return the privileges of the user on a calendar, from its permissions (RFC 3744 section 5.4): reading, then
        writing its objects as the calendar module allows it. The properties of the calendar are not written: neither
        DAV:write-properties, nor DAV:write, which holds it."""
        privileges: list[str] = [DAV_READ, CALDAV_READ_FREE_BUSY]
        if permissions is None:
            return DavPrivilegeSet(privileges=tuple(privileges))
        levels: tuple[CalendarShareLevel, ...] = (
            permissions.public_level,
            permissions.confidential_level,
            permissions.private_level,
        )
        if CalendarShareLevel.MODIFY in levels:
            privileges.append(DAV_WRITE_CONTENT)
        if permissions.can_create:
            privileges.append(DAV_BIND)
        if permissions.can_delete:
            privileges.append(DAV_UNBIND)
        return DavPrivilegeSet(privileges=tuple(privileges))
