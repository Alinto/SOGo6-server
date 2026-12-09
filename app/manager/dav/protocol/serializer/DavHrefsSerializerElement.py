from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.serializer.DavHrefSerializerElement import DavHrefSerializerElement
from app.utils.serializer.Serializer import Serializer


class DavHrefsSerializerElement(Serializer[DavHrefs, list[Element]]):
    """Write the hrefs of a property as its href elements, each one by DavHrefSerializerElement."""

    def __init__(self) -> None:
        self._href_serializer: DavHrefSerializerElement = DavHrefSerializerElement()

    def serialize(self, data: DavHrefs) -> list[Element]:
        """Return one href element per href."""
        return [self._href_serializer.serialize(href) for href in data.hrefs]
