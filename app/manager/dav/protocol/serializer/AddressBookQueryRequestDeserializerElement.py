from __future__ import annotations

import re

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CARDDAV_FILTER, CARDDAV_LIMIT, CARDDAV_NRESULTS
from app.manager.dav.protocol.model.AddressBookQueryRequest import AddressBookQueryRequest
from app.manager.dav.protocol.serializer.AddressBookFilterDeserializerElement import (
    AddressBookFilterDeserializerElement,
)
from app.manager.dav.protocol.serializer.AddressDataRequestDeserializerElement import (
    AddressDataRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.PropfindRequestDeserializerElement import PropfindRequestDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class AddressBookQueryRequestDeserializerElement(Deserializer[Element, AddressBookQueryRequest]):
    """Read the element of a report addressbook-query (RFC 6352 section 10.3)."""

    def __init__(self) -> None:
        self._propfind_deserializer: PropfindRequestDeserializerElement = PropfindRequestDeserializerElement()
        self._filter_deserializer: AddressBookFilterDeserializerElement = AddressBookFilterDeserializerElement()
        self._address_data_deserializer: AddressDataRequestDeserializerElement = AddressDataRequestDeserializerElement()

    def deserialize(self, data: Element) -> AddressBookQueryRequest:
        """
        Read the properties asked, the filter, the address-data and the number of objects asked at most.

        :param data: The addressbook-query element
        :type data: Element
        :raises RequestException: ERROR_DAV_XML_INVALID for a query without one filter, or a limit that is not
            digits, or the errors of the filter
        :return: The report asked
        :rtype: AddressBookQueryRequest
        """
        filters: list[Element] = data.findall(CARDDAV_FILTER)
        if len(filters) != 1:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        nresults: str | None = data.findtext(f"{CARDDAV_LIMIT}/{CARDDAV_NRESULTS}")
        if nresults is not None and not re.fullmatch(r"[0-9]{1,10}", nresults.strip()):
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return AddressBookQueryRequest(
            propfind=self._propfind_deserializer.deserialize(data),
            addressbook_filter=self._filter_deserializer.deserialize(filters[0]),
            address_data=self._address_data_deserializer.deserialize(data),
            limit=int(nresults) if nresults is not None else None,
        )
