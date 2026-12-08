from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement

from app.manager.dav.protocol.DavProtocolConst import DAV_PRIVILEGE
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.utils.serializer.Serializer import Serializer


class DavPrivilegeSetSerializerElement(Serializer[DavPrivilegeSet, list[Element]]):
    """Write privileges as the privilege elements of a property or of an error (RFC 3744 sections 5.4 and 7.1.1)."""

    def serialize(self, data: DavPrivilegeSet) -> list[Element]:
        """Return one privilege element per privilege, holding its name."""
        elements: list[Element] = []
        for privilege in data.privileges:
            element: Element = Element(DAV_PRIVILEGE)
            SubElement(element, privilege)
            elements.append(element)
        return elements
