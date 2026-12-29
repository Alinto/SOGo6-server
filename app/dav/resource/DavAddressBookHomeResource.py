from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_ADDRESSBOOK_HOME
from app.dav.DavPath import DavPath
from app.dav.resource.DavAddressBookResource import DavAddressBookResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavProtocolConst import (
    CARDDAV_ADDRESSBOOK,
    DAV_BIND,
    DAV_COLLECTION,
    DAV_DISPLAYNAME,
    DAV_SUPPORTED_PRIVILEGE_SET,
)
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.DavHref import DavHref
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.contact.InterfaceDavContact import InterfaceDavContact
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavProps import DavProps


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

    def _member_collection_types(self) -> frozenset[DavName]:
        return frozenset({DAV_COLLECTION, CARDDAV_ADDRESSBOOK})

    def _create_collection(self, name: str, props: DavProps) -> None:
        """Create an address book of the user (see InterfaceDavContact.create_addressbook).

        :raises BugException: for a home built without its interface, by the principal, which creates nothing
        :raises DavPrivilegeException: for an account signed in with an alias, naming DAV:bind on the home (RFC 3744
            section 7.1.1)
        """
        if self._contact_interface is None:
            raise BugException(f"Address book created in {self.path}, built without its interface")
        try:
            self._contact_interface.create_addressbook(name=name, props=props)
        except RequestException as ex:
            if ex.error is not err.ERROR_CONTACT_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(error=ex.error, href=DavHref(path=self.path), privilege=DAV_BIND) from ex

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
