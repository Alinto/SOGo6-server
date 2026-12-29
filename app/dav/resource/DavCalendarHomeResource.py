from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_CALENDAR_HOME
from app.dav.DavPath import DavPath
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavResource import DavResource
from app.dav.resource.DavScheduleOutboxResource import DavScheduleOutboxResource
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR,
    CALDAV_MANAGED_ATTACHMENTS_SERVER_URL,
    DAV_COLLECTION,
    DAV_DISPLAYNAME,
)
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavText import DavText

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavProps import DavProps


class DavCalendarHomeResource(DavResource):
    """Collection of the calendars of the user (RFC 4791 section 6.2.1)."""

    def __init__(self, account: DavAccount, calendar_interface: InterfaceDavCalendar) -> None:
        super().__init__(path=DavPath.calendar_home(account), account=account)
        self._calendar_interface: InterfaceDavCalendar = calendar_interface

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the writes of the user (see
        InterfaceDavCalendar.schedules)."""
        return self._calendar_interface.schedules()

    def children(self) -> list[DavResource]:
        """Return the calendars of the user, each one under its name in the path, then its scheduling outbox while the
        server sends its invitations: the Apple clients look for it here, not at the schedule-outbox-URL of the
        principal, and ask the busy time of the attendees only to an outbox they list. The inbox, always empty, is not
        listed."""
        children: list[DavResource] = [
            DavCalendarResource(
                account=self._account, name=name, properties=properties, calendar_interface=self._calendar_interface
            )
            for name, properties in self._calendar_interface.get_all_calendars().items()
        ]
        if self._calendar_interface.schedules():
            children.append(
                DavScheduleOutboxResource(account=self._account, calendar_interface=self._calendar_interface)
            )
        return children

    def _member_collection_types(self) -> frozenset[DavName]:
        return frozenset({DAV_COLLECTION, CALDAV_CALENDAR})

    def _create_collection(self, name: str, props: DavProps) -> None:
        """Create a calendar of the user (see InterfaceDavCalendar.create_calendar)."""
        self._calendar_interface.create_calendar(name=name, props=props)

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        return {DAV_DISPLAYNAME: DavText(value=DAV_CALENDAR_HOME)}

    def _asked_properties(self) -> dict[DavName, DavPropValue]:
        """Return the server of the files of the events, empty: a client reaches them with the scheme and the
        authority of the home (RFC 8607 section 6.1), whatever URL a proxy wrote in their ATTACH."""
        return {CALDAV_MANAGED_ATTACHMENTS_SERVER_URL: DavHrefs(hrefs=())}

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION,)
