from __future__ import annotations

from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_CALENDAR_CONTENT_TYPE, DAV_FILE_METHODS
from app.dav.DavPath import DavPath
from app.dav.DavTag import DavTag
from app.dav.model.DavContent import DavContent
from app.dav.resource.DavResource import DavResource

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendarFreeBusy import InterfaceDavCalendarFreeBusy
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class DavFreeBusyResource(DavResource):
    """Busy time of an account of the server, read by its address at <address>/freebusy.ifb: the Internet free/busy
    address Outlook asks for each attendee (%NAME%@%SERVER%), as SOGo 5 served it. A VCALENDAR computed at each
    request (see InterfaceDavCalendarFreeBusy.get_account_freebusy_ics), served over plain HTTP and kept out of the
    caches.
    """

    def __init__(self, account: DavAccount, address: str, calendar_interface: InterfaceDavCalendarFreeBusy) -> None:
        super().__init__(path=DavPath.freebusy(account=account, address=address), account=account)
        self._address: str = address
        self._calendar_interface: InterfaceDavCalendarFreeBusy = calendar_interface

    def content(self) -> DavContent:
        """Return the busy time of the address, its entity tag a digest of it.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an address of no account or of an account without
            calendar
        """
        body: bytes = self._calendar_interface.get_account_freebusy_ics(self._address).encode("utf-8")
        return DavContent(
            body=body,
            content_type=DAV_CALENDAR_CONTENT_TYPE,
            etag=DavTag.content_tag(body),
            headers={"Cache-Control": "private, no-store"},
        )

    def methods(self) -> frozenset[str]:
        return DAV_FILE_METHODS

    def has_content(self) -> bool:
        return True

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        return {}

    def _resource_types(self) -> tuple[DavName, ...]:
        return ()
