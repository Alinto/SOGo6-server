from dataclasses import replace

from app.dav.DavConst import DAV_CALENDAR_COMPONENTS
from app.dav.DavTag import DavTag
from app.dav.serializer.CalendarPermissionsSerializerDavProps import CalendarPermissionsSerializerDavProps
from app.manager.dav.protocol.DavProtocolConst import (
    APPLE_ICAL_CALENDAR_COLOR,
    APPLE_ICAL_CALENDAR_ORDER,
    CALDAV_CALENDAR_DESCRIPTION,
    CALDAV_CALENDAR_TIMEZONE,
    CALDAV_MAX_RESOURCE_SIZE,
    CALDAV_SCHEDULE_CALENDAR_TRANSP,
    CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET,
    CALENDARSERVER_GETCTAG,
    DAV_DISPLAYNAME,
)
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.CalendarConst import MAX_EVENT_ICS_BYTES
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.utils.serializer.Serializer import Serializer


class CalCalendarSerializerDavProps(Serializer[CalCalendar, DavProps]):
    """Convert a calendar into the properties of its collection, by name. DavCalendarResource adds the path, the
    privileges defined and the reports served."""

    def __init__(self) -> None:
        self._timezone_serializer: CalCalendarTimezoneSerializerIcal = CalCalendarTimezoneSerializerIcal()
        self._permissions_serializer: CalendarPermissionsSerializerDavProps = CalendarPermissionsSerializerDavProps()

    def serialize(self, data: CalCalendar) -> DavProps:
        """Return the name, the change tag and the components of the calendar, then its color, its description and its
        position among the calendars of the account when it has them, its time zone written by the calendar module,
        whether its objects make its owner busy, the size of its objects at most and the privileges of the user, read
        only without permissions. On a calendar shared with the user and subscribed to, the user writes the properties
        when it writes the content: the name it gives the calendar for itself only (see
        InterfaceDavCalendar.update_calendar)."""
        properties: dict[DavName, DavPropValue] = {
            DAV_DISPLAYNAME: DavText(value=data.name),
            CALENDARSERVER_GETCTAG: DavText(value=DavTag.collection_tag(data.ctag)),
            CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET: DavComponentSet(components=DAV_CALENDAR_COMPONENTS),
        }
        if data.color:
            properties[APPLE_ICAL_CALENDAR_COLOR] = DavText(value=data.color)
        if data.description:
            properties[CALDAV_CALENDAR_DESCRIPTION] = DavText(value=data.description)
        if data.display_order is not None:
            properties[APPLE_ICAL_CALENDAR_ORDER] = DavText(value=str(data.display_order))
        properties[CALDAV_CALENDAR_TIMEZONE] = DavText(value=self._timezone_serializer.serialize(data))
        properties[CALDAV_SCHEDULE_CALENDAR_TRANSP] = DavScheduleTransp(opaque=data.include_in_freebusy)
        properties[CALDAV_MAX_RESOURCE_SIZE] = DavText(value=str(MAX_EVENT_ICS_BYTES))
        permissions: CalendarPermissions = data.permissions or CalendarPermissions.denied()
        if data.subscribed:
            # The subscriber edits the calendar as far as its own name goes
            permissions = replace(permissions, can_edit_calendar=True)
        properties.update(self._permissions_serializer.serialize(permissions).values)
        return DavProps(values=properties)
