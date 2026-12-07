from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_ALLPROP, DAV_INCLUDE, DAV_PROP, DAV_PROPNAME
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.utils.serializer.Deserializer import Deserializer


class PropfindRequestDeserializerElement(Deserializer[Element, PropfindRequest]):
    """Read the properties asked by a PROPFIND (RFC 4918 section 14.20), or by a report as in a PROPFIND (RFC 4791
    sections 9.5 and 9.10), in an element already parsed."""

    def deserialize(self, data: Element) -> PropfindRequest:
        """Return the properties asked by the first prop, propname or allprop of the element, the ones of an allprop
        without any, as for a PROPFIND without body. An allprop adds the properties of its include element."""
        for child in data:
            if child.tag == DAV_PROP:
                return PropfindRequest(kind=PropfindKind.PROP, props=tuple(prop.tag for prop in child))
            if child.tag == DAV_PROPNAME:
                return PropfindRequest(kind=PropfindKind.PROPNAME)
            if child.tag == DAV_ALLPROP:
                include: Element | None = data.find(DAV_INCLUDE)
                included: tuple[str, ...] = tuple(prop.tag for prop in include) if include is not None else ()
                return PropfindRequest(kind=PropfindKind.ALLPROP, props=included)
        return PropfindRequest(kind=PropfindKind.ALLPROP)
