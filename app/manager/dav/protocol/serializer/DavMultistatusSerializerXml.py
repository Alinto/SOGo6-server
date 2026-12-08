from __future__ import annotations

from xml.etree.ElementTree import Element, tostring

from app.manager.dav.protocol.DavProtocolConst import DAV_MULTISTATUS
from app.manager.dav.protocol.model.DavMultistatus import DavMultistatus
from app.manager.dav.protocol.serializer.DavPropResponseSerializerElement import DavPropResponseSerializerElement
from app.utils.serializer.Serializer import Serializer


class DavMultistatusSerializerXml(Serializer[DavMultistatus, bytes]):
    """Write a multistatus body (RFC 4918 section 13): the response of each resource, written by
    DavPropResponseSerializerElement."""

    def __init__(self) -> None:
        self._response_serializer: DavPropResponseSerializerElement = DavPropResponseSerializerElement()

    def serialize(self, data: DavMultistatus) -> bytes:
        """Write the multistatus in UTF-8, with its XML declaration."""
        multistatus: Element = Element(DAV_MULTISTATUS)
        multistatus.extend(self._response_serializer.serialize(response) for response in data.responses)
        return tostring(multistatus, encoding="utf-8", xml_declaration=True)
