from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_CALENDAR_REPORTS, DAV_DELETABLE_COLLECTION_METHODS, DAV_MAX_ATTACHMENT_SIZE
from app.dav.DavPath import DavPath
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR,
    CALDAV_MAX_ATTACHMENT_SIZE,
    CALDAV_MAX_ATTACHMENTS_PER_RESOURCE,
    CALDAV_READ_FREE_BUSY,
    DAV_BIND,
    DAV_COLLECTION,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_DISPLAYNAME,
    DAV_READ,
    DAV_SUPPORTED_PRIVILEGE_SET,
    DAV_UNBIND,
    DAV_WRITE,
    DAV_WRITE_CONTENT,
    DAV_WRITE_PROPERTIES,
)
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.CalendarConst import MAX_EVENT_FILES
from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from datetime import datetime

    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavProps import DavProps
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest


class DavCalendarResource(DavResource):
    """Calendar collection of the user (RFC 4791 section 4.2).

    ``name`` is the segment of the calendar in the path (see DavPath): a request naming the default calendar by
    its key instead of "personal" gets the path it asked for. ``properties`` are the ones of the calendar, as
    InterfaceDavCalendar gives them. It keeps the calendar interface to list its objects.
    """

    # Privileges defined on a calendar: reading, which aggregates the reading of the free busy time, and writing
    # (RFC 3744 sections 3.2 and 5.3, RFC 4791 section 6.1.1). The ones of the user are among its properties.
    _SUPPORTED_PRIVILEGES: DavSupportedPrivilegeSet = DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(
                privilege=DAV_READ,
                description="Read the calendar and its objects",
                contained=(
                    DavSupportedPrivilege(privilege=CALDAV_READ_FREE_BUSY, description="Read the free busy time"),
                ),
            ),
            DavSupportedPrivilege(
                privilege=DAV_WRITE,
                description="Write the calendar and its objects",
                contained=(
                    DavSupportedPrivilege(
                        privilege=DAV_WRITE_PROPERTIES, description="Write the properties of the calendar"
                    ),
                    DavSupportedPrivilege(privilege=DAV_WRITE_CONTENT, description="Replace an object"),
                    DavSupportedPrivilege(privilege=DAV_BIND, description="Add an object"),
                    DavSupportedPrivilege(privilege=DAV_UNBIND, description="Remove an object"),
                ),
            ),
        )
    )

    def __init__(
        self,
        account: DavAccount,
        name: str,
        properties: DavProps,
        calendar_interface: InterfaceDavCalendar,
    ) -> None:
        super().__init__(path=DavPath.calendar(account=account, name=name), account=account)
        self._name: str = name
        self._properties: DavProps = properties
        self._calendar_interface: InterfaceDavCalendar = calendar_interface

    def children(self) -> list[DavResource]:
        """Return the objects of the calendar, each one under its name."""
        return [
            self._calendar_object(object_name=object_name, properties=properties)
            for object_name, properties in self._calendar_interface.get_all_events(self._name).items()
        ]

    def resources_named(self, hrefs: tuple[DavHref, ...]) -> dict[str, DavResource]:
        """Return, by path, the objects of the calendar named by the hrefs, read for their names only."""
        object_names: list[str] = []
        for href in hrefs:
            object_name: str | None = DavPath.calendar_object_name(
                account=self._account, calendar_name=self._name, path=href.path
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
        """Create an object of the calendar, an event or a task, from the iCalendar received (see
        DavCalendarObjectResource.read_body and InterfaceDavCalendar.create_event). A calendar is never created this
        way.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for a name no object is served under, or the errors of
            the body and of the creation
        :raises DavPrivilegeException: when the calendar module refuses it for lack of rights, naming DAV:bind on the
            calendar (RFC 3744 section 7.1.1)
        """
        object_name: str | None = DavPath.calendar_object_name(
            account=self._account, calendar_name=self._name, path=self.path + name
        )
        if object_name is None:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        ics: str = DavCalendarObjectResource.read_body(body=body, media_type=media_type, charset=charset)
        try:
            self._calendar_interface.create_event(calendar_name=self._name, object_name=object_name, body=ics)
        except RequestException as ex:
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(error=ex.error, href=DavHref(path=self.path), privilege=DAV_BIND) from ex

    def update_properties(self, props: DavProps) -> None:
        """Write the properties of the calendar a PROPPATCH sets and removes, all of them or none (see
        InterfaceDavCalendar.update_calendar). The calendar module checks the rights; the request is refused before for
        a user not granted DAV:write-properties among the privileges served (see CalCalendarSerializerDavProps), as on
        a calendar shared read only; on one the user subscribed to and writes, only its own name changes. The removal of
        a property it does not have is left out.

        :raises DavPrivilegeException: for a user not granted DAV:write-properties, or refused by the calendar module,
            naming this privilege on the calendar (RFC 3744 section 7.1.1)
        :raises DavPropertyException: naming each property refused, the name of the default one among them
        """
        privileges: DavPropValue | None = self._properties.values.get(DAV_CURRENT_USER_PRIVILEGE_SET)
        if not isinstance(privileges, DavPrivilegeSet) or DAV_WRITE_PROPERTIES not in privileges.privileges:
            raise DavPrivilegeException(
                error=err.ERROR_CALENDAR_ACCESS_DENIED, href=DavHref(path=self.path), privilege=DAV_WRITE_PROPERTIES
            )
        present: DavProps = self._without_absent_removals(props)
        if not (present.values or present.removed):
            return
        try:
            self._calendar_interface.update_calendar(calendar_name=self._name, props=present)
        except RequestException as ex:
            if ex.error is err.ERROR_CALENDAR_DEFAULT_NOT_RENAMABLE:
                # The default one keeps its name: the property alone is refused (RFC 4918 section 9.2)
                raise DavPropertyException(refused={DAV_DISPLAYNAME: ex.error}) from ex
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(
                error=ex.error, href=DavHref(path=self.path), privilege=DAV_WRITE_PROPERTIES
            ) from ex

    def methods(self) -> frozenset[str]:
        """Return the methods of a collection, and DELETE: a calendar is deleted by its owner."""
        return DAV_DELETABLE_COLLECTION_METHODS

    def delete(self, reply: bool = True) -> None:
        """Delete the calendar and its objects (see InterfaceDavCalendar.delete_calendar): the default calendar is
        refused by the calendar module. ``reply`` is for a calendar object: deleting a calendar sends no message.

        :raises RequestException: ERROR_CALENDAR_DEFAULT_NOT_DELETABLE for the default calendar, or the error of the
            deletion
        :raises DavPrivilegeException: for a calendar shared with the user, naming DAV:unbind on the home of its
            calendars (RFC 3744 section 7.1.1)
        """
        try:
            self._calendar_interface.delete_calendar(calendar_name=self._name)
        except RequestException as ex:
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(
                error=ex.error, href=DavHref(path=DavPath.calendar_home(self._account)), privilege=DAV_UNBIND
            ) from ex

    def free_busy_ics(self, start: datetime | None, end: datetime | None, objects: bool) -> str:
        """Return the VCALENDAR of the busy time of the calendar over a time range, a bound None being open, without
        busy time when its objects are not asked (Depth 0)."""
        return self._calendar_interface.get_freebusy_ics(
            calendar_name=self._name, start=start, end=end, objects=objects
        )

    def _calendar_object(self, object_name: str, properties: DavProps) -> DavCalendarObjectResource:
        """Return an object of the calendar, from its name and its properties."""
        return DavCalendarObjectResource(
            account=self._account,
            calendar_name=self._name,
            object_name=object_name,
            properties=properties,
            calendar_interface=self._calendar_interface,
        )

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the writes of the user (see
        InterfaceDavCalendar.schedules)."""
        return self._calendar_interface.schedules()

    def reports(self) -> tuple[DavName, ...]:
        return DAV_CALENDAR_REPORTS

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        """Return the properties of the calendar, then the privileges defined on it."""
        properties: dict[DavName, DavPropValue] = dict(self._properties.values)
        properties[DAV_SUPPORTED_PRIVILEGE_SET] = DavCalendarResource._SUPPORTED_PRIVILEGES
        return properties

    def _asked_properties(self) -> dict[DavName, DavPropValue]:
        """Return the limits of the files of the events of the calendar (RFC 8607 sections 6.2 and 6.3)."""
        return {
            CALDAV_MAX_ATTACHMENT_SIZE: DavText(value=str(DAV_MAX_ATTACHMENT_SIZE)),
            CALDAV_MAX_ATTACHMENTS_PER_RESOURCE: DavText(value=str(MAX_EVENT_FILES)),
        }

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION, CALDAV_CALENDAR)
