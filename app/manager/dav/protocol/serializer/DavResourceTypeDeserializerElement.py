from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.serializer.DavNameDeserializerElement import DavNameDeserializerElement
from app.utils.serializer.Deserializer import Deserializer


class DavResourceTypeDeserializerElement(Deserializer[Element, DavResourceType]):
    """Read the value of the resourcetype property an extended MKCOL sets: the names of its child elements (RFC 4918
    section 15.9, RFC 5689 section 3)."""

    def __init__(self) -> None:
        self._name_deserializer: DavNameDeserializerElement = DavNameDeserializerElement()

    def deserialize(self, data: Element) -> DavResourceType:
        """Return the types the property names, as DAV:collection."""
        return DavResourceType(types=tuple(self._name_deserializer.deserialize(child) for child in data))
