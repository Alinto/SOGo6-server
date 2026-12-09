from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement

from app.manager.dav.protocol.DavProtocolConst import DAV_PRIVILEGE
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.utils.serializer.Serializer import Serializer


class DavPrivilegeSerializerElement(Serializer[DavPrivilege, Element]):
    """Write a privilege element (RFC 3744 section 5.4): of current-user-privilege-set, of a supported privilege or
    of an error."""

    def serialize(self, data: DavPrivilege) -> Element:
        """Return the privilege element holding the empty element of its name."""
        element: Element = Element(DAV_PRIVILEGE)
        SubElement(element, data.name.clark)
        return element
