from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_ALLPROP, DAV_PROP, DAV_PROPNAME
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.utils.serializer.Deserializer import Deserializer


class PropfindRequestDeserializerElement(Deserializer[Element, PropfindRequest]):
    """Read the properties asked by a report calendar-multiget, as in a PROPFIND (RFC 4791 section 9.10)."""

    def deserialize(self, data: Element) -> PropfindRequest:
        """Return the properties asked by the element of the report: without prop, propname nor allprop, the ones of
        an allprop, as for a PROPFIND."""
        propfind: PropfindRequest = PropfindRequest(kind=PropfindKind.ALLPROP)
        for child in data:
            if child.tag == DAV_PROP:
                propfind = PropfindRequest(kind=PropfindKind.PROP, props=tuple(prop.tag for prop in child))
            elif child.tag == DAV_PROPNAME:
                propfind = PropfindRequest(kind=PropfindKind.PROPNAME)
            elif child.tag == DAV_ALLPROP:
                propfind = PropfindRequest(kind=PropfindKind.ALLPROP)
        return propfind
