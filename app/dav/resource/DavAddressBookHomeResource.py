from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_ADDRESSBOOK_HOME
from app.dav.DavPath import DavPath
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavProtocolConst import DAV_COLLECTION, DAV_DISPLAYNAME
from app.manager.dav.protocol.model.DavText import DavText

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class DavAddressBookHomeResource(DavResource):
    """Collection of the address books of the user (RFC 6352 section 7.1.1)."""

    def __init__(self, account: DavAccount) -> None:
        super().__init__(path=DavPath.addressbook_home(account), account=account)

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        return {DAV_DISPLAYNAME: DavText(value=DAV_ADDRESSBOOK_HOME)}

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION,)
