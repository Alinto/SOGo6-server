from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement, tostring

from app.manager.dav.protocol.DavProtocolConst import DAV_ERROR, DAV_RESOURCE
from app.manager.dav.protocol.model.DavError import DavError
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.serializer.DavHrefsSerializerElement import DavHrefsSerializerElement
from app.manager.dav.protocol.serializer.DavPrivilegeSetSerializerElement import DavPrivilegeSetSerializerElement
from app.utils.serializer.Serializer import Serializer


class DavErrorSerializerXml(Serializer[DavError, bytes]):
    """Write the body of an error response (RFC 4918 section 16): an error element holding the condition the
    request failed, an empty element but for the filter refused and the privilege lacking, whose resource and
    privilege are written as in a multistatus."""

    def __init__(self) -> None:
        self._hrefs_serializer: DavHrefsSerializerElement = DavHrefsSerializerElement()
        self._privilege_set_serializer: DavPrivilegeSetSerializerElement = DavPrivilegeSetSerializerElement()

    def serialize(self, data: DavError) -> bytes:
        """Write the error in UTF-8, with its XML declaration."""
        error: Element = Element(DAV_ERROR)
        condition: Element = SubElement(error, data.condition)
        if data.refused_filter is not None:
            SubElement(condition, data.refused_filter.element, {"name": data.refused_filter.name})
        if data.href is not None and data.privilege is not None:
            resource: Element = SubElement(condition, DAV_RESOURCE)
            resource.extend(self._hrefs_serializer.serialize(DavHrefs(hrefs=(data.href,))))
            resource.extend(self._privilege_set_serializer.serialize(DavPrivilegeSet(privileges=(data.privilege,))))
        return tostring(error, encoding="utf-8", xml_declaration=True)
