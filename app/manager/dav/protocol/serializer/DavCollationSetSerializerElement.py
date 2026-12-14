from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CARDDAV_SUPPORTED_COLLATION
from app.manager.dav.protocol.model.DavCollationSet import DavCollationSet
from app.utils.serializer.Serializer import Serializer


class DavCollationSetSerializerElement(Serializer[DavCollationSet, list[Element]]):
    """Write the collations of an address book as the supported-collation elements of its supported-collation-set
    property (RFC 6352 section 8.3.1)."""

    def serialize(self, data: DavCollationSet) -> list[Element]:
        """Return one supported-collation element per collation, holding its identifier."""
        elements: list[Element] = []
        for collation in data.collations:
            element: Element = Element(CARDDAV_SUPPORTED_COLLATION.clark)
            element.text = collation.value
            elements.append(element)
        return elements
