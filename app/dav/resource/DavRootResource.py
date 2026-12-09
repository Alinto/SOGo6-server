from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.resource.DavPrincipalResource import DavPrincipalResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavProtocolConst import DAV_COLLECTION

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
    from app.manager.dav.protocol.model.DavName import DavName


class DavRootResource(DavResource):
    """Root of the DAV tree. Its only member is the principal of the account of the request: the other
    accounts are not listed. It keeps the calendar interface to build the principal."""

    def __init__(self, account: DavAccount, calendar_interface: InterfaceDavCalendar) -> None:
        super().__init__(path=account.root, account=account)
        self._calendar_interface: InterfaceDavCalendar = calendar_interface

    def children(self) -> list[DavResource]:
        """Return the principal of the account."""
        return [DavPrincipalResource(account=self._account, calendar_interface=self._calendar_interface)]

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION,)
