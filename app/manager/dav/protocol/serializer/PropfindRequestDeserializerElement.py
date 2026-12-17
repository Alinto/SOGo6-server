from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import (
    DAV_ALLPROP,
    DAV_INCLUDE,
    DAV_MAX_PROPERTIES,
    DAV_PROP,
    DAV_PROPNAME,
)
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.serializer.DavNameDeserializerElement import DavNameDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class PropfindRequestDeserializerElement(Deserializer[Element, PropfindRequest]):
    """Read the properties asked by a PROPFIND (RFC 4918 section 14.20), or by a report as in a PROPFIND (RFC 4791
    sections 9.5 and 9.10), in an element already parsed."""

    def __init__(self) -> None:
        self._name_deserializer: DavNameDeserializerElement = DavNameDeserializerElement()

    def deserialize(self, data: Element) -> PropfindRequest:
        """Return the properties asked by the first prop, propname or allprop of the element, the ones of an allprop
        without any, as for a PROPFIND without body. An allprop adds the properties of its include element.

        :raises RequestException: ERROR_DAV_REQUEST_TOO_LARGE for more than DAV_MAX_PROPERTIES properties
        """
        for child in data:
            if child.tag == DAV_PROP:
                return PropfindRequest(kind=PropfindKind.PROP, props=self._names(child))
            if child.tag == DAV_PROPNAME:
                return PropfindRequest(kind=PropfindKind.PROPNAME)
            if child.tag == DAV_ALLPROP:
                include: Element | None = data.find(DAV_INCLUDE)
                included: tuple[DavName, ...] = self._names(include) if include is not None else ()
                return PropfindRequest(kind=PropfindKind.ALLPROP, props=included)
        return PropfindRequest(kind=PropfindKind.ALLPROP)

    def _names(self, parent: Element) -> tuple[DavName, ...]:
        """Return the names of the properties a prop or include element lists, each once: a response answers each
        property for each resource.

        :raises RequestException: ERROR_DAV_REQUEST_TOO_LARGE for more than DAV_MAX_PROPERTIES properties
        """
        names: tuple[DavName, ...] = tuple(dict.fromkeys(self._name_deserializer.deserialize(prop) for prop in parent))
        if len(names) > DAV_MAX_PROPERTIES:
            raise RequestException(error=err.ERROR_DAV_REQUEST_TOO_LARGE)
        return names
