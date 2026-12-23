from __future__ import annotations

from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_OBJECT_REPORTS
from app.dav.DavPath import DavPath
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_SCHEDULE_DELIVER,
    CALDAV_SCHEDULE_DELIVER_INVITE,
    CALDAV_SCHEDULE_DELIVER_REPLY,
    CALDAV_SCHEDULE_INBOX,
    CALDAV_SCHEDULE_QUERY_FREEBUSY,
    DAV_COLLECTION,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_READ,
    DAV_SUPPORTED_PRIVILEGE_SET,
)
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendarBase import InterfaceDavCalendarBase
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class DavScheduleInboxResource(DavResource):
    """Scheduling inbox of the user (RFC 6638 section 2.2), always empty: the server delivers the invitations by mail
    and keeps no scheduling message. It completes the outbox for the clients that ask for both before asking busy
    time (see DavResourceResolver), and answers their calendar-query and calendar-multiget with no object."""

    # Every scheduling privilege of an inbox is declared (RFC 6638 sections 6 and 6.3), none held: nothing is
    # delivered to the inbox
    _SUPPORTED_PRIVILEGES: DavSupportedPrivilegeSet = DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(privilege=DAV_READ, description="Read the inbox"),
            DavSupportedPrivilege(
                privilege=CALDAV_SCHEDULE_DELIVER,
                description="Receive scheduling messages",
                contained=(
                    DavSupportedPrivilege(
                        privilege=CALDAV_SCHEDULE_DELIVER_INVITE,
                        description="Receive the scheduling messages of an organizer",
                    ),
                    DavSupportedPrivilege(
                        privilege=CALDAV_SCHEDULE_DELIVER_REPLY, description="Receive the replies of an attendee"
                    ),
                    DavSupportedPrivilege(
                        privilege=CALDAV_SCHEDULE_QUERY_FREEBUSY, description="Be asked for busy time"
                    ),
                ),
            ),
        )
    )

    def __init__(self, account: DavAccount, calendar_interface: InterfaceDavCalendarBase) -> None:
        super().__init__(path=DavPath.schedule_inbox(account), account=account)
        self._calendar_interface: InterfaceDavCalendarBase = calendar_interface

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the user (see InterfaceDavCalendarBase.schedules)."""
        return self._calendar_interface.schedules()

    def reports(self) -> tuple[DavName, ...]:
        return DAV_OBJECT_REPORTS

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        return {
            DAV_CURRENT_USER_PRIVILEGE_SET: DavPrivilegeSet(privileges=(DAV_READ,)),
            DAV_SUPPORTED_PRIVILEGE_SET: DavScheduleInboxResource._SUPPORTED_PRIVILEGES,
        }

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION, CALDAV_SCHEDULE_INBOX)
