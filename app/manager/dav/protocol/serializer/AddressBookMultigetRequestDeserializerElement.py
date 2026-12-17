from __future__ import annotations

from typing import TYPE_CHECKING
from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.AddressBookMultigetRequest import AddressBookMultigetRequest
from app.manager.dav.protocol.serializer.AddressDataRequestDeserializerElement import (
    AddressDataRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.DavHrefsDeserializerElement import DavHrefsDeserializerElement
from app.manager.dav.protocol.serializer.PropfindRequestDeserializerElement import PropfindRequestDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavHref import DavHref


class AddressBookMultigetRequestDeserializerElement(Deserializer[Element, AddressBookMultigetRequest]):
    """Read the element of a report addressbook-multiget (RFC 6352 section 10.7). Unknown elements are ignored, as
    WebDAV requires for its extensions (RFC 4918 section 17)."""

    def __init__(self) -> None:
        self._propfind_deserializer: PropfindRequestDeserializerElement = PropfindRequestDeserializerElement()
        self._address_data_deserializer: AddressDataRequestDeserializerElement = AddressDataRequestDeserializerElement()
        self._hrefs_deserializer: DavHrefsDeserializerElement = DavHrefsDeserializerElement()

    def deserialize(self, data: Element) -> AddressBookMultigetRequest:
        """
        Read the properties asked, the address-data and the paths of the address objects.

        :param data: The addressbook-multiget element
        :type data: Element
        :raises RequestException: ERROR_DAV_XML_INVALID for an addressbook-multiget without href or with an href that
            is not a URI, ERROR_DAV_REQUEST_TOO_LARGE for more than DAV_MAX_HREFS paths or DAV_MAX_PROPERTIES
            properties (see DavHrefsDeserializerElement, PropfindRequestDeserializerElement)
        :return: The report asked
        :rtype: AddressBookMultigetRequest
        """
        hrefs: tuple[DavHref, ...] = self._hrefs_deserializer.deserialize(data).hrefs
        if not hrefs:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return AddressBookMultigetRequest(
            propfind=self._propfind_deserializer.deserialize(data),
            hrefs=hrefs,
            address_data=self._address_data_deserializer.deserialize(data),
        )
