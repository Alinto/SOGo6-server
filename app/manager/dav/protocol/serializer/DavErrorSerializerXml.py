from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement, tostring

from app.manager.dav.protocol.DavProtocolConst import DAV_ERROR, DAV_RESOURCE
from app.manager.dav.protocol.model.DavError import DavError
from app.manager.dav.protocol.serializer.DavHrefSerializerElement import DavHrefSerializerElement
from app.manager.dav.protocol.serializer.DavPrivilegeSerializerElement import DavPrivilegeSerializerElement
from app.manager.dav.protocol.serializer.DavRefusedFilterSerializerElement import DavRefusedFilterSerializerElement
from app.utils.serializer.Serializer import Serializer


class DavErrorSerializerXml(Serializer[DavError, bytes]):
    """Write the body of an error response (RFC 4918 section 16): an error element holding the condition the
    request failed, an empty element but for the filter refused and the privilege lacking, each one written by its
    serializer."""

    def __init__(self) -> None:
        self._href_serializer: DavHrefSerializerElement = DavHrefSerializerElement()
        self._privilege_serializer: DavPrivilegeSerializerElement = DavPrivilegeSerializerElement()
        self._refused_filter_serializer: DavRefusedFilterSerializerElement = DavRefusedFilterSerializerElement()

    def serialize(self, data: DavError) -> bytes:
        """Write the error in UTF-8, with its XML declaration."""
        error: Element = Element(DAV_ERROR)
        condition: Element = SubElement(error, data.condition.clark)
        if data.refused_filter is not None:
            condition.append(self._refused_filter_serializer.serialize(data.refused_filter))
        if data.href is not None and data.privilege is not None:
            resource: Element = SubElement(condition, DAV_RESOURCE)
            resource.append(self._href_serializer.serialize(data.href))
            resource.append(self._privilege_serializer.serialize(data.privilege))
        return tostring(error, encoding="utf-8", xml_declaration=True)
