from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_ADDRESSBOOK_HOME
from app.dav.DavPath import DavPath
from app.dav.resource.DavAddressBookResource import DavAddressBookResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavProtocolConst import DAV_COLLECTION, DAV_DISPLAYNAME, DAV_SUPPORTED_PRIVILEGE_SET
from app.manager.dav.protocol.model.DavText import DavText

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.contact.InterfaceDavContact import InterfaceDavContact
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class DavAddressBookHomeResource(DavResource):
    """Collection of the address books of the user (RFC 6352 section 7.1.1). ``contact_interface`` lists them: the
    principal builds the home without it, for its own properties, never listing the members of its members."""

    def __init__(self, account: DavAccount, contact_interface: InterfaceDavContact | None = None) -> None:
        super().__init__(path=DavPath.addressbook_home(account), account=account)
        self._contact_interface: InterfaceDavContact | None = contact_interface

    def children(self) -> list[DavResource]:
        """Return the address books of the user, each one under its name in the path."""
        if self._contact_interface is None:
            return []
        contact_interface: InterfaceDavContact = self._contact_interface
        return [
            DavAddressBookResource(
                account=self._account, name=name, properties=properties, contact_interface=contact_interface
            )
            for name, properties in contact_interface.get_all_addressbooks().items()
        ]

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        """Return the name of the home and, read with its interface, the privileges of the user on the address book of
        the account (see InterfaceDavContact.get_addressbook_home) with the ones defined on it (RFC 3744 section
        5.3)."""
        properties: dict[DavName, DavPropValue] = {DAV_DISPLAYNAME: DavText(value=DAV_ADDRESSBOOK_HOME)}
        if self._contact_interface is not None:
            home: dict[DavName, DavPropValue] = self._contact_interface.get_addressbook_home().values
            if home:
                properties.update(home)
                properties[DAV_SUPPORTED_PRIVILEGE_SET] = DavAddressBookResource.SUPPORTED_PRIVILEGES
        return properties

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION,)
