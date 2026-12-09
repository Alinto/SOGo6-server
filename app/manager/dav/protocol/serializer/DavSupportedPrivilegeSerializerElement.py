from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement

from app.manager.dav.protocol.DavProtocolConst import (
    DAV_ABSTRACT,
    DAV_DESCRIPTION,
    DAV_DESCRIPTION_LANGUAGE,
    DAV_SUPPORTED_PRIVILEGE,
    XML_LANG,
)
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.serializer.DavPrivilegeSerializerElement import DavPrivilegeSerializerElement
from app.utils.serializer.Serializer import Serializer


class DavSupportedPrivilegeSerializerElement(Serializer[DavSupportedPrivilege, Element]):
    """Write a supported privilege (RFC 3744 section 5.3): its privilege, whether it is abstract, its description, then
    the privileges it aggregates, written the same way."""

    def __init__(self) -> None:
        self._privilege_serializer: DavPrivilegeSerializerElement = DavPrivilegeSerializerElement()

    def serialize(self, data: DavSupportedPrivilege) -> Element:
        """Return the supported-privilege element."""
        element: Element = Element(DAV_SUPPORTED_PRIVILEGE)
        element.append(self._privilege_serializer.serialize(data.privilege))
        if data.abstract:
            SubElement(element, DAV_ABSTRACT)
        SubElement(element, DAV_DESCRIPTION, attrib={XML_LANG: DAV_DESCRIPTION_LANGUAGE}).text = data.description
        element.extend(self.serialize(contained) for contained in data.contained)
        return element
