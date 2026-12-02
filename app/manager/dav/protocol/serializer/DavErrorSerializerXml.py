from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement, tostring

from app.manager.dav.protocol.DavHref import DavHref
from app.manager.dav.protocol.DavProtocolConst import DAV_ERROR, DAV_HREF, DAV_PRIVILEGE, DAV_RESOURCE
from app.manager.dav.protocol.model.DavError import DavError
from app.utils.serializer.Serializer import Serializer


class DavErrorSerializerXml(Serializer[DavError, bytes]):
    """Write the body of an error response (RFC 4918 section 16): an error element holding the condition the
    request failed, an empty element but for the filter refused and the privilege lacking."""

    def serialize(self, data: DavError) -> bytes:
        """Write the error in UTF-8, with its XML declaration."""
        error: Element = Element(DAV_ERROR)
        condition: Element = SubElement(error, data.condition)
        if data.refused_filter is not None:
            SubElement(condition, data.refused_filter.element, {"name": data.refused_filter.name})
        if data.href is not None and data.privilege is not None:
            resource: Element = SubElement(condition, DAV_RESOURCE)
            SubElement(resource, DAV_HREF).text = DavHref.encode(data.href)
            SubElement(SubElement(resource, DAV_PRIVILEGE), data.privilege)
        return tostring(error, encoding="utf-8", xml_declaration=True)
