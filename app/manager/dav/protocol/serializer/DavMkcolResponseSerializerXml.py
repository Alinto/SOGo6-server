from __future__ import annotations

from xml.etree.ElementTree import Element, tostring

from app.manager.dav.protocol.DavProtocolConst import DAV_MKCOL_RESPONSE, DAV_PROPSTAT
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.serializer.DavPropResponseSerializerElement import DavPropResponseSerializerElement
from app.utils.serializer.Serializer import Serializer


class DavMkcolResponseSerializerXml(Serializer[DavPropResponse, bytes]):
    """Write the body of an extended MKCOL refused for its properties (RFC 5689 section 3): a mkcol-response holding
    the propstats of the response of the collection, written by DavPropResponseSerializerElement, without its href."""

    def __init__(self) -> None:
        self._response_serializer: DavPropResponseSerializerElement = DavPropResponseSerializerElement()

    def serialize(self, data: DavPropResponse) -> bytes:
        """Write the mkcol-response in UTF-8, with its XML declaration."""
        mkcol_response: Element = Element(DAV_MKCOL_RESPONSE)
        mkcol_response.extend(child for child in self._response_serializer.serialize(data) if child.tag == DAV_PROPSTAT)
        return tostring(mkcol_response, encoding="utf-8", xml_declaration=True)
