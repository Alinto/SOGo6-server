from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_CALENDAR_CONTENT_TYPE, DAV_OBJECT_REPORTS
from app.dav.DavPath import DavPath
from app.dav.model.DavContent import DavContent
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavProtocolConst import DAV_GETETAG, DAV_UNBIND, DAV_WRITE_CONTENT
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange


class DavCalendarObjectResource(DavResource):
    """Object of a calendar (RFC 4791 section 4.1): the events and tasks of one UID.

    ``calendar_name`` is the segment of its calendar in the path, ``object_name`` the name of the object (see DavPath).
    ``properties`` are the ones of the object, as InterfaceDavCalendar gives them, its entity tag included. It keeps the
    calendar interface to read its content.
    """

    def __init__(
        self,
        account: DavAccount,
        calendar_name: str,
        object_name: str,
        properties: dict[str, DavPropValue],
        calendar_interface: InterfaceDavCalendar,
    ) -> None:
        super().__init__(
            path=DavPath.calendar_object(account=account, calendar_name=calendar_name, object_name=object_name),
            account=account,
        )
        self._calendar_name: str = calendar_name
        self._object_name: str = object_name
        self._properties: dict[str, DavPropValue] = properties
        self._calendar_interface: InterfaceDavCalendar = calendar_interface

    def content(self) -> DavContent:
        """Return the object as a VCALENDAR, with the entity tag of its properties."""
        ics: str = self._calendar_interface.get_event_ics(
            calendar_name=self._calendar_name, object_name=self._object_name
        )
        return DavContent(
            body=ics.encode("utf-8"), content_type=DAV_CALENDAR_CONTENT_TYPE, etag=str(self._properties[DAV_GETETAG])
        )

    def calendar_data(self, expand: DavTimeRange | None) -> str | None:
        """Return the VCALENDAR of the object, or of its instances over the time range of an expand, None without
        instance in that range."""
        if expand is None:
            return self._calendar_interface.get_event_ics(
                calendar_name=self._calendar_name, object_name=self._object_name
            )
        return self._calendar_interface.get_event_instances_ics(
            calendar_name=self._calendar_name, object_name=self._object_name, start=expand.start, end=expand.end
        )

    def write(self, body: bytes, media_type: str, charset: str | None) -> None:
        """Replace the object by the iCalendar received, checked by the interface (see
        InterfaceDavCalendar.update_event).

        :raises DavPrivilegeException: when the calendar module refuses it for lack of rights, naming DAV:write-content
            on the object (RFC 3744 section 7.1.1)
        """
        try:
            self._calendar_interface.update_event(
                calendar_name=self._calendar_name,
                object_name=self._object_name,
                body=body,
                media_type=media_type,
                charset=charset,
            )
        except RequestException as ex:
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(error=ex.error, href=self.path, privilege=DAV_WRITE_CONTENT) from ex

    def delete(self) -> None:
        """Delete the object, with all its events and tasks (see InterfaceDavCalendar.delete_event).

        :raises DavPrivilegeException: when the calendar module refuses it for lack of rights, naming DAV:unbind on
            the calendar of the object (RFC 3744 appendix B)
        """
        try:
            self._calendar_interface.delete_event(calendar_name=self._calendar_name, object_name=self._object_name)
        except RequestException as ex:
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise
            calendar_path: str = DavPath.calendar(account=self._account, name=self._calendar_name)
            raise DavPrivilegeException(error=ex.error, href=calendar_path, privilege=DAV_UNBIND) from ex

    def resources_matching(self, query: DavQueryRequest) -> list[DavResource]:
        """Return the object itself when the query selects it.

        :raises RequestException: ERROR_DAV_REPORT_NOT_SUPPORTED for a query other than calendar-query, refused before
            by reports()
        """
        if not isinstance(query, CalendarQueryRequest):
            raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
        matching: dict[str, dict[str, DavPropValue]] = self._calendar_interface.get_all_events_matching(
            calendar_name=self._calendar_name,
            calendar_filter=query.calendar_filter,
            timezone_ics=query.timezone,
            object_names=[self._object_name],
        )
        return [self] if self._object_name in matching else []

    def has_content(self) -> bool:
        return True

    def reports(self) -> tuple[str, ...]:
        return DAV_OBJECT_REPORTS

    def _own_properties(self) -> dict[str, DavPropValue]:
        return dict(self._properties)

    def _resource_types(self) -> tuple[str, ...]:
        return ()
