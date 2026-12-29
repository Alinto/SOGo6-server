from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavCardFilter import DavCardFilter
from app.dav.DavConst import DAV_ADDRESSBOOK_REPORTS, DAV_DELETABLE_COLLECTION_METHODS
from app.dav.DavPath import DavPath
from app.dav.resource.DavAddressObjectResource import DavAddressObjectResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import (
    CARDDAV_ADDRESSBOOK,
    DAV_BIND,
    DAV_COLLECTION,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_DISPLAYNAME,
    DAV_READ,
    DAV_SUPPORTED_PRIVILEGE_SET,
    DAV_UNBIND,
    DAV_WRITE,
    DAV_WRITE_CONTENT,
    DAV_WRITE_PROPERTIES,
)
from app.manager.dav.protocol.model.AddressBookQueryRequest import AddressBookQueryRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.contact.InterfaceDavContact import InterfaceDavContact
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavProps import DavProps
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest


class DavAddressBookResource(DavResource):
    """Address book collection of the user (RFC 6352 section 5.2).

    ``name`` is the segment of the address book in the path (see DavPath): a request naming the default address book by
    its key instead of "personal" gets the path it asked for. ``properties`` are the ones of the address book, as
    InterfaceDavContact gives them. It keeps the contact interface to list its objects.
    """

    # Privileges defined on an address book: reading and writing (RFC 3744 sections 3.2 and 5.3), defined on the home of
    # the address books too (see DavAddressBookHomeResource). The ones of the user are among its properties.
    SUPPORTED_PRIVILEGES: DavSupportedPrivilegeSet = DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(privilege=DAV_READ, description="Read the address book and its objects"),
            DavSupportedPrivilege(
                privilege=DAV_WRITE,
                description="Write the address book and its objects",
                contained=(
                    DavSupportedPrivilege(
                        privilege=DAV_WRITE_PROPERTIES, description="Write the properties of the address book"
                    ),
                    DavSupportedPrivilege(privilege=DAV_WRITE_CONTENT, description="Replace an object"),
                    DavSupportedPrivilege(privilege=DAV_BIND, description="Add an object"),
                    DavSupportedPrivilege(privilege=DAV_UNBIND, description="Remove an object"),
                ),
            ),
        )
    )

    def __init__(
        self,
        account: DavAccount,
        name: str,
        properties: DavProps,
        contact_interface: InterfaceDavContact,
    ) -> None:
        super().__init__(path=DavPath.addressbook(account=account, name=name), account=account)
        self._name: str = name
        self._properties: DavProps = properties
        self._contact_interface: InterfaceDavContact = contact_interface

    def children(self) -> list[DavResource]:
        """Return the contacts and the lists of the address book, each one under its name."""
        return [
            self._address_object(object_name=object_name, properties=properties)
            for object_name, properties in self._contact_interface.get_all_contacts(self._name).items()
        ]

    def resources_named(self, hrefs: tuple[DavHref, ...]) -> dict[str, DavResource]:
        """Return, by path, the objects of the address book named by the hrefs, read for their names only."""
        object_names: list[str] = []
        for href in hrefs:
            object_name: str | None = DavPath.addressbook_object_name(
                account=self._account, addressbook_name=self._name, path=href.path
            )
            if object_name is not None:
                object_names.append(object_name)
        objects: list[DavAddressObjectResource] = [
            self._address_object(object_name=object_name, properties=properties)
            for object_name, properties in self._contact_interface.get_all_contacts(
                addressbook_name=self._name, object_names=object_names
            ).items()
        ]
        return {address_object.path: address_object for address_object in objects}

    def resources_matching(self, query: DavQueryRequest) -> list[DavResource]:
        """Return the objects of the address book whose vCard, in the version the query asks, meets its filter (see
        DavCardFilter); a directory reads in its source the ones holding the text the filter looks for.

        :raises RequestException: ERROR_DAV_REPORT_NOT_SUPPORTED for a query other than addressbook-query, refused
            before by reports()
        """
        if not isinstance(query, AddressBookQueryRequest):
            raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
        card_filter: DavCardFilter = DavCardFilter()
        objects: list[DavAddressObjectResource] = [
            self._address_object(object_name=object_name, properties=properties)
            for object_name, properties in self._contact_interface.get_all_contacts(
                addressbook_name=self._name, search=card_filter.search_text(query.addressbook_filter)
            ).items()
        ]
        return [
            address_object
            for address_object in objects
            if card_filter.matches(address_object.address_data(query.address_data), query.addressbook_filter)
        ]

    def create_member(self, name: str, body: bytes, media_type: str, charset: str | None) -> None:
        """Create an object of the address book, a contact or a list, from the vCard received (see
        DavAddressObjectResource.read_body and InterfaceDavContact.create_contact). An address book is never created
        this way.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for a name no object is served under, or the errors of
            the body and of the creation
        :raises DavPrivilegeException: when the contacts module refuses it for lack of rights, naming DAV:bind on the
            address book (RFC 3744 section 7.1.1)
        """
        object_name: str | None = DavPath.addressbook_object_name(
            account=self._account, addressbook_name=self._name, path=self.path + name
        )
        if object_name is None:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        vcard: str = DavAddressObjectResource.read_body(body=body, media_type=media_type, charset=charset)
        try:
            self._contact_interface.create_contact(addressbook_name=self._name, object_name=object_name, body=vcard)
        except RequestException as ex:
            if ex.error is not err.ERROR_CONTACT_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(error=ex.error, href=DavHref(path=self.path), privilege=DAV_BIND) from ex

    def update_properties(self, props: DavProps) -> None:
        """Write the properties of the address book a PROPPATCH sets and removes, all of them or none (see
        InterfaceDavContact.update_addressbook), as a calendar does (DavCalendarResource.update_properties): refused
        before for a user not granted DAV:write-properties among the privileges served; on one the user subscribed to,
        only its own name changes. The removal of a property it does not have is left out.

        :raises DavPrivilegeException: for a user not granted DAV:write-properties, or refused by the contacts module,
            naming this privilege on the address book (RFC 3744 section 7.1.1)
        :raises DavPropertyException: naming each property refused, the name of the default one among them
        """
        privileges: DavPropValue | None = self._properties.values.get(DAV_CURRENT_USER_PRIVILEGE_SET)
        if not isinstance(privileges, DavPrivilegeSet) or DAV_WRITE_PROPERTIES not in privileges.privileges:
            raise DavPrivilegeException(
                error=err.ERROR_CONTACT_ACCESS_DENIED, href=DavHref(path=self.path), privilege=DAV_WRITE_PROPERTIES
            )
        present: DavProps = self._without_absent_removals(props)
        if not (present.values or present.removed):
            return
        try:
            self._contact_interface.update_addressbook(addressbook_name=self._name, props=present)
        except RequestException as ex:
            if ex.error is err.ERROR_CONTACT_DEFAULT_NOT_RENAMABLE:
                # The default one keeps its name: the property alone is refused (RFC 4918 section 9.2)
                raise DavPropertyException(refused={DAV_DISPLAYNAME: ex.error}) from ex
            if ex.error is not err.ERROR_CONTACT_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(
                error=ex.error, href=DavHref(path=self.path), privilege=DAV_WRITE_PROPERTIES
            ) from ex

    def methods(self) -> frozenset[str]:
        """Return the methods of a collection, and DELETE: an address book is deleted by its owner."""
        return DAV_DELETABLE_COLLECTION_METHODS

    def delete(self, reply: bool = True) -> None:
        """Delete the address book, its contacts and its lists (see InterfaceDavContact.delete_addressbook): the
        default address book is refused by the contacts module. ``reply`` is for a calendar object.

        :raises RequestException: ERROR_CONTACT_DEFAULT_NOT_DELETABLE for the default address book, or the error of the
            deletion
        :raises DavPrivilegeException: for a directory or an address book shared with the user, naming DAV:unbind on
            the home of its address books (RFC 3744 section 7.1.1)
        """
        try:
            self._contact_interface.delete_addressbook(addressbook_name=self._name)
        except RequestException as ex:
            if ex.error is not err.ERROR_CONTACT_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(
                error=ex.error, href=DavHref(path=DavPath.addressbook_home(self._account)), privilege=DAV_UNBIND
            ) from ex

    def _address_object(self, object_name: str, properties: DavProps) -> DavAddressObjectResource:
        """Return an object of the address book, from its name and its properties."""
        return DavAddressObjectResource(
            account=self._account,
            addressbook_name=self._name,
            object_name=object_name,
            properties=properties,
            contact_interface=self._contact_interface,
        )

    def reports(self) -> tuple[DavName, ...]:
        return DAV_ADDRESSBOOK_REPORTS

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        """Return the properties of the address book, then the privileges defined on it."""
        properties: dict[DavName, DavPropValue] = dict(self._properties.values)
        properties[DAV_SUPPORTED_PRIVILEGE_SET] = DavAddressBookResource.SUPPORTED_PRIVILEGES
        return properties

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION, CARDDAV_ADDRESSBOOK)
