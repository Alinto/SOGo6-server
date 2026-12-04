from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_CALENDAR_REPORTS
from app.dav.DavPath import DavPath
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR,
    CALDAV_READ_FREE_BUSY,
    DAV_COLLECTION,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_READ,
    DAV_SUPPORTED_PRIVILEGE_SET,
)
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from datetime import datetime

    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest


class DavCalendarResource(DavResource):
    """Calendar collection of the user (RFC 4791 section 4.2).

    ``name`` is the segment of the calendar in the path (see DavPath): a request naming the default calendar by
    its key instead of "personal" gets the path it asked for. ``properties`` are the ones of the calendar, as
    InterfaceDavCalendar gives them. It keeps the calendar interface to list its objects.
    """

    # Privileges defined on a calendar, all granted to the user: reading, which aggregates the reading of the free
    # busy time (RFC 3744 section 5.3, RFC 4791 section 6.1.1). Writing comes with the writing of the calendars.
    _SUPPORTED_PRIVILEGES: DavSupportedPrivilegeSet = DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(
                privilege=DAV_READ,
                description="Read the calendar and its objects",
                contained=(
                    DavSupportedPrivilege(privilege=CALDAV_READ_FREE_BUSY, description="Read the free busy time"),
                ),
            ),
        )
    )
    # An aggregate privilege is listed with the privileges it holds (RFC 3744 section 5.4)
    _USER_PRIVILEGES: DavPrivilegeSet = DavPrivilegeSet(privileges=(DAV_READ, CALDAV_READ_FREE_BUSY))

    def __init__(
        self,
        account: DavAccount,
        name: str,
        properties: dict[str, DavPropValue],
        calendar_interface: InterfaceDavCalendar,
    ) -> None:
        super().__init__(path=DavPath.calendar(account=account, name=name), account=account)
        self._name: str = name
        self._properties: dict[str, DavPropValue] = properties
        self._calendar_interface: InterfaceDavCalendar = calendar_interface

    def children(self) -> list[DavResource]:
        """Return the objects of the calendar, each one under its name."""
        return [
            self._calendar_object(object_name=object_name, properties=properties)
            for object_name, properties in self._calendar_interface.get_all_events(self._name).items()
        ]

    def resources_named(self, paths: tuple[str, ...]) -> dict[str, DavResource]:
        """Return, by path, the objects of the calendar named by the paths, read for their names only."""
        object_names: list[str] = []
        for path in paths:
            object_name: str | None = DavPath.calendar_object_name(
                account=self._account, calendar_name=self._name, path=path
            )
            if object_name is not None:
                object_names.append(object_name)
        objects: list[DavCalendarObjectResource] = [
            self._calendar_object(object_name=object_name, properties=properties)
            for object_name, properties in self._calendar_interface.get_all_events(
                calendar_name=self._name, object_names=object_names
            ).items()
        ]
        return {calendar_object.path: calendar_object for calendar_object in objects}

    def resources_matching(self, query: DavQueryRequest) -> list[DavResource]:
        """Return the objects of the calendar the query selects.

        :raises RequestException: ERROR_DAV_REPORT_NOT_SUPPORTED for a query other than calendar-query, refused before
            by reports()
        """
        if not isinstance(query, CalendarQueryRequest):
            raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
        return [
            self._calendar_object(object_name=object_name, properties=properties)
            for object_name, properties in self._calendar_interface.get_all_events_matching(
                calendar_name=self._name, calendar_filter=query.calendar_filter, timezone_ics=query.timezone
            ).items()
        ]

    def create_member(self, name: str, body: bytes, media_type: str, charset: str | None) -> None:
        """Create an object of the calendar, an event or a task, from the iCalendar received, checked by the interface
        (see InterfaceDavCalendar.create_event). A calendar is never created this way.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for a name no object is served under, or the errors of
            the iCalendar and of the creation
        """
        object_name: str | None = DavPath.calendar_object_name(
            account=self._account, calendar_name=self._name, path=self.path + name
        )
        if object_name is None:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        self._calendar_interface.create_event(
            calendar_name=self._name,
            object_name=object_name,
            body=body,
            media_type=media_type,
            charset=charset,
        )

    def free_busy_ics(self, start: datetime | None, end: datetime | None, objects: bool) -> str:
        """Return the VCALENDAR of the busy time of the calendar over a time range, a bound None being open, without
        busy time when its objects are not asked (Depth 0)."""
        return self._calendar_interface.get_freebusy_ics(
            calendar_name=self._name, start=start, end=end, objects=objects
        )

    def _calendar_object(self, object_name: str, properties: dict[str, DavPropValue]) -> DavCalendarObjectResource:
        """Return an object of the calendar, from its name and its properties."""
        return DavCalendarObjectResource(
            account=self._account,
            calendar_name=self._name,
            object_name=object_name,
            properties=properties,
            calendar_interface=self._calendar_interface,
        )

    def reports(self) -> tuple[str, ...]:
        return DAV_CALENDAR_REPORTS

    def _own_properties(self) -> dict[str, DavPropValue]:
        """Return the properties of the calendar, then the privileges, reading only so that clients show the calendar
        read only."""
        properties: dict[str, DavPropValue] = dict(self._properties)
        properties[DAV_SUPPORTED_PRIVILEGE_SET] = DavCalendarResource._SUPPORTED_PRIVILEGES
        properties[DAV_CURRENT_USER_PRIVILEGE_SET] = DavCalendarResource._USER_PRIVILEGES
        return properties

    def _resource_types(self) -> tuple[str, ...]:
        return (DAV_COLLECTION, CALDAV_CALENDAR)
