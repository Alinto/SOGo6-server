from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import (
    CARDDAV_ADDRESS_DATA,
    CARDDAV_VCARD_MEDIA_TYPE,
    CARDDAV_VCARD_VERSION_DEFAULT,
    DAV_PROP,
)
from app.manager.dav.protocol.model.AddressDataRequest import AddressDataRequest
from app.utils.serializer.Deserializer import Deserializer


class AddressDataRequestDeserializerElement(Deserializer[Element, AddressDataRequest]):
    """Read the address-data asked by a report (RFC 6352 section 10.4): its media type and its version, vCard 3.0 by
    default. Its prop elements are not read: the whole address object is answered."""

    def deserialize(self, data: Element) -> AddressDataRequest:
        """Return the address-data asked by the element of the report, in its prop, the defaults when none is asked."""
        address_data: Element | None = data.find(f"{DAV_PROP}/{CARDDAV_ADDRESS_DATA.clark}")
        if address_data is None:
            return AddressDataRequest()
        return AddressDataRequest(
            media_type=address_data.get("content-type", CARDDAV_VCARD_MEDIA_TYPE).strip().lower(),
            version=address_data.get("version", CARDDAV_VCARD_VERSION_DEFAULT).strip(),
        )
