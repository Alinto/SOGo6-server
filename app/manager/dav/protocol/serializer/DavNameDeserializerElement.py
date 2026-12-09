from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavName import DavName
from app.utils.serializer.Deserializer import Deserializer


class DavNameDeserializerElement(Deserializer[Element, DavName]):
    """Read the name of an element of a request, as a property asked by a PROPFIND or written by a PROPPATCH."""

    def deserialize(self, data: Element) -> DavName:
        """Return the namespace and the local name of the tag, in the Clark notation of ElementTree."""
        namespace, separator, name = data.tag.partition("}")
        if not separator:
            return DavName(namespace="", name=data.tag)
        return DavName(namespace=namespace.removeprefix("{"), name=name)
