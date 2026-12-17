from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavCardFilter import DavCardFilter
from app.dav.DavConst import (
    DAV_ADDRESS_OBJECT_METHODS,
    DAV_ADDRESSBOOK_REPORTS,
    DAV_VCARD_CONTENT_TYPE,
    DAV_VCARD_VERSIONS,
)
from app.dav.DavPath import DavPath
from app.dav.model.DavContent import DavContent
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavProtocolConst import (
    CARDDAV_VCARD_MEDIA_TYPE,
    CARDDAV_VCARD_MEDIA_TYPES,
    DAV_GETETAG,
    DAV_UNBIND,
    DAV_WRITE_CONTENT,
    VCARD_CHARSETS,
    VCARD_DEFAULT_CHARSET,
)
from app.manager.dav.protocol.model.AddressBookQueryRequest import AddressBookQueryRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavText import DavText
from app.module.contact.ContactConst import MAX_CONTACT_VCARD_BYTES
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.contact.InterfaceDavContact import InterfaceDavContact
    from app.manager.cache.CacheLock import CacheLock
    from app.manager.dav.protocol.model.AddressDataRequest import AddressDataRequest
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavProps import DavProps
    from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest


class DavAddressObjectResource(DavResource):
    """Address object of an address book (RFC 6352 section 5.1): a contact, or a distribution list as a vCard group.

    ``addressbook_name`` is the segment of its address book in the path, ``object_name`` the name of the object (see
    DavPath). ``properties`` are the ones of the object, as InterfaceDavContact gives them, its entity tag included. It
    keeps the contact interface to read its content.
    """

    def __init__(
        self,
        account: DavAccount,
        addressbook_name: str,
        object_name: str,
        properties: DavProps,
        contact_interface: InterfaceDavContact,
    ) -> None:
        super().__init__(
            path=DavPath.addressbook_object(
                account=account, addressbook_name=addressbook_name, object_name=object_name
            ),
            account=account,
        )
        self._addressbook_name: str = addressbook_name
        self._object_name: str = object_name
        self._properties: DavProps = properties
        self._contact_interface: InterfaceDavContact = contact_interface

    def content(self) -> DavContent:
        """Return the object as a vCard 3.0, the version every client reads, with the entity tag of its properties.
        A client asking another version reads it by a report (see address_data)."""
        vcard: str = self._contact_interface.get_contact_vcard(
            addressbook_name=self._addressbook_name, object_name=self._object_name, version=DAV_VCARD_VERSIONS[0]
        )
        etag: DavPropValue = self._properties.values[DAV_GETETAG]
        if not isinstance(etag, DavText):
            raise BugException("getetag read without a text")
        return DavContent(body=vcard.encode("utf-8"), content_type=DAV_VCARD_CONTENT_TYPE, etag=etag.value)

    def address_data(self, address_data: AddressDataRequest) -> str:
        """Return the vCard of the object in the version a report asks (RFC 6352 section 10.4).

        :raises RequestException: ERROR_DAV_ADDRESS_DATA_CONVERSION_NOT_SUPPORTED for a type other than vCard or a
            version the server does not write
        """
        if address_data.media_type != CARDDAV_VCARD_MEDIA_TYPE or address_data.version not in DAV_VCARD_VERSIONS:
            raise RequestException(error=err.ERROR_DAV_ADDRESS_DATA_CONVERSION_NOT_SUPPORTED)
        return self._contact_interface.get_contact_vcard(
            addressbook_name=self._addressbook_name, object_name=self._object_name, version=address_data.version
        )

    def write(self, body: bytes, media_type: str, charset: str | None, keep_answers: bool = False) -> None:
        """Replace the contact or the list by the vCard received (see read_body and InterfaceDavContact.update_contact).
        An address object is no scheduling object: ``keep_answers`` does not apply.

        :raises DavPrivilegeException: when the contacts module refuses it for lack of rights, naming DAV:write-content
            on the object (RFC 3744 section 7.1.1)
        """
        vcard: str = DavAddressObjectResource.read_body(body=body, media_type=media_type, charset=charset)
        try:
            self._contact_interface.update_contact(
                addressbook_name=self._addressbook_name, object_name=self._object_name, body=vcard
            )
        except RequestException as ex:
            if ex.error is not err.ERROR_CONTACT_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(
                error=ex.error, href=DavHref(path=self.path), privilege=DAV_WRITE_CONTENT
            ) from ex

    def lock(self) -> CacheLock:
        """Return the lock of the contact or the list of the object (see InterfaceDavContact.lock_contact)."""
        return self._contact_interface.lock_contact(
            addressbook_name=self._addressbook_name, object_name=self._object_name
        )

    def delete(self, reply: bool = True) -> None:
        """Delete the contact or the list (see InterfaceDavContact.delete_contact). ``reply`` concerns the invitations
        of a calendar only.

        :raises DavPrivilegeException: when the contacts module refuses it for lack of rights, naming DAV:unbind on
            the address book of the object (RFC 3744 appendix B)
        """
        try:
            self._contact_interface.delete_contact(
                addressbook_name=self._addressbook_name, object_name=self._object_name
            )
        except RequestException as ex:
            if ex.error is not err.ERROR_CONTACT_ACCESS_DENIED:
                raise
            addressbook_path: str = DavPath.addressbook(account=self._account, name=self._addressbook_name)
            raise DavPrivilegeException(
                error=ex.error, href=DavHref(path=addressbook_path), privilege=DAV_UNBIND
            ) from ex

    def resources_matching(self, query: DavQueryRequest) -> list[DavResource]:
        """Return the object itself when its vCard meets the filter of the query.

        :raises RequestException: ERROR_DAV_REPORT_NOT_SUPPORTED for a query other than addressbook-query, refused
            before by reports()
        """
        if not isinstance(query, AddressBookQueryRequest):
            raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
        matching: bool = DavCardFilter().matches(self.address_data(query.address_data), query.addressbook_filter)
        return [self] if matching else []

    def methods(self) -> frozenset[str]:
        return DAV_ADDRESS_OBJECT_METHODS

    def has_content(self) -> bool:
        return True

    def reports(self) -> tuple[DavName, ...]:
        return DAV_ADDRESSBOOK_REPORTS

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        return dict(self._properties.values)

    def _resource_types(self) -> tuple[DavName, ...]:
        return ()

    @staticmethod
    def read_body(body: bytes, media_type: str, charset: str | None) -> str:
        """
        Return the vCard text of the body of a write, once its type, its charset and its size are accepted (RFC 6352
        section 6.3.2.1).

        :param body: The body of the request
        :type body: bytes
        :param media_type: The type of the body, in lowercase without its parameters: text/vcard, or text/x-vcard of
            the older clients
        :type media_type: str
        :param charset: The charset of the body, None for UTF-8 (RFC 6350 section 3.1)
        :type charset: str | None
        :raises RequestException: ERROR_DAV_ADDRESS_DATA_NOT_SUPPORTED for another type or a charset other than UTF-8
            and US-ASCII, ERROR_DAV_ADDRESS_OBJECT_TOO_LARGE for a body longer than MAX_CONTACT_VCARD_BYTES,
            ERROR_DAV_ADDRESS_DATA_INVALID for a body that is not text in its charset or holds a NUL character
        :return: The text of the body
        :rtype: str
        """
        encoding: str = VCARD_DEFAULT_CHARSET if charset is None else charset.lower()
        if media_type not in CARDDAV_VCARD_MEDIA_TYPES or encoding not in VCARD_CHARSETS:
            raise RequestException(error=err.ERROR_DAV_ADDRESS_DATA_NOT_SUPPORTED)
        if len(body) > MAX_CONTACT_VCARD_BYTES:
            raise RequestException(error=err.ERROR_DAV_ADDRESS_OBJECT_TOO_LARGE)
        try:
            vcard: str = body.decode(encoding)
        except UnicodeDecodeError as ex:
            raise RequestException(error=err.ERROR_DAV_ADDRESS_DATA_INVALID) from ex
        # A NUL character, which no vCard holds, cannot be stored either
        if "\x00" in vcard:
            raise RequestException(error=err.ERROR_DAV_ADDRESS_DATA_INVALID)
        return vcard
