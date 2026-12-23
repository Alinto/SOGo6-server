from __future__ import annotations

from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_OUTBOX_COMPONENTS, DAV_OUTBOX_METHODS
from app.dav.DavPath import DavPath
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_MAX_ATTENDEES_PER_INSTANCE,
    CALDAV_SCHEDULE_OUTBOX,
    CALDAV_SCHEDULE_SEND,
    CALDAV_SCHEDULE_SEND_FREEBUSY,
    CALDAV_SCHEDULE_SEND_INVITE,
    CALDAV_SCHEDULE_SEND_REPLY,
    CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET,
    DAV_COLLECTION,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_READ,
    DAV_SUPPORTED_PRIVILEGE_SET,
)
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.serializer.DavScheduleResponseSerializerXml import DavScheduleResponseSerializerXml
from app.module.calendar.CalendarConst import MAX_FREEBUSY_ATTENDEES

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendarFreeBusy import InterfaceDavCalendarFreeBusy
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class DavScheduleOutboxResource(DavResource):
    """Scheduling outbox of the user (RFC 6638 section 2.1): an empty collection receiving its busy time requests,
    served while the server sends the invitations of the user (see DavResourceResolver)."""

    # Every scheduling privilege of an outbox is declared (RFC 6638 sections 6 and 6.3), the user holding only the one
    # of asking busy time: the server sends the invitations and the replies, which are never posted
    _SUPPORTED_PRIVILEGES: DavSupportedPrivilegeSet = DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(privilege=DAV_READ, description="Read the outbox"),
            DavSupportedPrivilege(
                privilege=CALDAV_SCHEDULE_SEND,
                description="Send scheduling messages",
                contained=(
                    DavSupportedPrivilege(
                        privilege=CALDAV_SCHEDULE_SEND_INVITE,
                        description="Send the scheduling messages of an organizer",
                    ),
                    DavSupportedPrivilege(
                        privilege=CALDAV_SCHEDULE_SEND_REPLY, description="Send the replies of an attendee"
                    ),
                    DavSupportedPrivilege(
                        privilege=CALDAV_SCHEDULE_SEND_FREEBUSY, description="Ask the busy time of calendar users"
                    ),
                ),
            ),
        )
    )

    def __init__(self, account: DavAccount, calendar_interface: InterfaceDavCalendarFreeBusy) -> None:
        super().__init__(path=DavPath.schedule_outbox(account), account=account)
        self._calendar_interface: InterfaceDavCalendarFreeBusy = calendar_interface

    def methods(self) -> frozenset[str]:
        return DAV_OUTBOX_METHODS

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the user (see InterfaceDavCalendarBase.schedules)."""
        return self._calendar_interface.schedules()

    def post(self, body: bytes, media_type: str, charset: str | None) -> bytes:
        """
        Return the XML answer to a busy time request, its body read as the one of a calendar object.

        :raises RequestException: ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED, ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE or
            ERROR_DAV_CALENDAR_DATA_INVALID for the body (see DavCalendarObjectResource.read_body), or the error of
            the request (see InterfaceDavCalendarFreeBusy.get_busy_times)
        """
        text: str = DavCalendarObjectResource.read_body(body=body, media_type=media_type, charset=charset)
        return DavScheduleResponseSerializerXml().serialize(self._calendar_interface.get_busy_times(text))

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        """Return the privileges of the user, reading the outbox and asking busy time (RFC 6638 section 6.2.4), the
        ones of the outbox, the number of attendees a request may ask, and the component of its requests, VFREEBUSY,
        without which the Apple clients ask no busy time (see DavCalendarHomeResource.children)."""
        return {
            DAV_CURRENT_USER_PRIVILEGE_SET: DavPrivilegeSet(privileges=(DAV_READ, CALDAV_SCHEDULE_SEND_FREEBUSY)),
            DAV_SUPPORTED_PRIVILEGE_SET: DavScheduleOutboxResource._SUPPORTED_PRIVILEGES,
            CALDAV_MAX_ATTENDEES_PER_INSTANCE: DavText(value=str(MAX_FREEBUSY_ATTENDEES)),
            CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET: DavComponentSet(components=DAV_OUTBOX_COMPONENTS),
        }

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION, CALDAV_SCHEDULE_OUTBOX)
