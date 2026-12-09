from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.utils.serializer.Serializer import Serializer


class DavResourceTypeSerializerElement(Serializer[DavResourceType, list[Element]]):
    """Write the types of a resource as the elements of its resourcetype property (RFC 4918 section 15.9)."""

    def serialize(self, data: DavResourceType) -> list[Element]:
        """Return one empty element per type."""
        return [Element(resource_type.clark) for resource_type in data.types]
