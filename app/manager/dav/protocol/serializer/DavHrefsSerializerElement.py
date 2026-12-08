from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavHref import DavHref
from app.manager.dav.protocol.DavProtocolConst import DAV_HREF
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.utils.serializer.Serializer import Serializer


class DavHrefsSerializerElement(Serializer[DavHrefs, list[Element]]):
    """Write hrefs as the href elements of a property or of an error (RFC 4918 section 14.7)."""

    def serialize(self, data: DavHrefs) -> list[Element]:
        """Return one href element per path, percent-encoded."""
        elements: list[Element] = []
        for href in data.hrefs:
            element: Element = Element(DAV_HREF)
            element.text = DavHref.encode(href)
            elements.append(element)
        return elements
