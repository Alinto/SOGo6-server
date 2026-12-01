from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_CALENDAR_CONTENT_TYPE, DAV_CALENDAR_REPORTS
from app.dav.DavPath import DavPath
from app.dav.model.DavContent import DavContent
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavProtocolConst import DAV_GETETAG, DAV_SUPPORTED_REPORT_SET
from app.manager.dav.protocol.model.DavReportSet import DavReportSet

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange


class DavCalendarObjectResource(DavResource):
    """Object of a calendar (RFC 4791 section 4.1), read only: the events and tasks of one UID.

    ``calendar_name`` is the segment of its calendar in the path, ``key`` the key of the object. ``properties`` are
    the ones of the object, as InterfaceDavCalendar gives them, its entity tag included. It keeps the calendar
    interface to read its content.
    """

    def __init__(
        self,
        account: DavAccount,
        calendar_name: str,
        key: str,
        properties: dict[str, DavPropValue],
        calendar_interface: InterfaceDavCalendar,
    ) -> None:
        super().__init__(
            path=DavPath.calendar_object(account=account, calendar_name=calendar_name, key=key), account=account
        )
        self._calendar_name: str = calendar_name
        self._key: str = key
        self._properties: dict[str, DavPropValue] = properties
        self._calendar_interface: InterfaceDavCalendar = calendar_interface

    def content(self) -> DavContent:
        """Return the object as a VCALENDAR, with the entity tag of its properties."""
        ics: str = self._calendar_interface.get_event_ics(calendar_name=self._calendar_name, key=self._key)
        return DavContent(
            body=ics.encode("utf-8"), content_type=DAV_CALENDAR_CONTENT_TYPE, etag=str(self._properties[DAV_GETETAG])
        )

    def calendar_data(self, expand: DavTimeRange | None) -> str | None:
        """Return the VCALENDAR of the object, or of its instances over the time range of an expand, None without
        instance in that range."""
        if expand is None:
            return self._calendar_interface.get_event_ics(calendar_name=self._calendar_name, key=self._key)
        return self._calendar_interface.get_event_instances_ics(
            calendar_name=self._calendar_name, key=self._key, start=expand.start, end=expand.end
        )

    def has_content(self) -> bool:
        return True

    def _own_properties(self) -> dict[str, DavPropValue]:
        """Return the properties of the object, then the reports."""
        properties: dict[str, DavPropValue] = dict(self._properties)
        properties[DAV_SUPPORTED_REPORT_SET] = DavReportSet(reports=DAV_CALENDAR_REPORTS)
        return properties

    def _resource_types(self) -> tuple[str, ...]:
        return ()
