from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CARDDAV_ADDRESS_DATA_TYPE, CARDDAV_VCARD_MEDIA_TYPE
from app.manager.dav.protocol.model.DavAddressDataTypeSet import DavAddressDataTypeSet
from app.utils.serializer.Serializer import Serializer


class DavAddressDataTypeSetSerializerElement(Serializer[DavAddressDataTypeSet, list[Element]]):
    """Write the versions of vCard of an address book as the address-data-type elements of its supported-address-data
    property (RFC 6352 section 6.2.2)."""

    def serialize(self, data: DavAddressDataTypeSet) -> list[Element]:
        """Return one address-data-type element per version, of the text/vcard media type."""
        return [
            Element(CARDDAV_ADDRESS_DATA_TYPE, attrib={"content-type": CARDDAV_VCARD_MEDIA_TYPE, "version": version})
            for version in data.versions
        ]
