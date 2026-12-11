from __future__ import annotations

from urllib.parse import quote
from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_HREF, DAV_PATH_SAFE
from app.manager.dav.protocol.model.DavHref import DavHref
from app.utils.serializer.Serializer import Serializer


class DavHrefSerializerElement(Serializer[DavHref, Element]):
    """Write an href element (RFC 4918 section 14.7): of a response, of a property or of an error."""

    def serialize(self, data: DavHref) -> Element:
        """Return the href element holding the path, percent-encoded."""
        element: Element = Element(DAV_HREF)
        element.text = DavHrefSerializerElement._encode(data.path)
        return element

    @staticmethod
    def _encode(path: str) -> str:
        """Percent-encode a path into a URI path (RFC 3986 section 3.3), keeping as is the characters a path
        segment allows: the "@" of the logins stays readable."""
        return quote(path, safe=DAV_PATH_SAFE)
