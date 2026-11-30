from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import (
    DAV_ALLPROP,
    DAV_INCLUDE,
    DAV_PROP,
    DAV_PROPFIND,
    DAV_PROPNAME,
)
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class PropfindRequestDeserializerXml(Deserializer[bytes, PropfindRequest]):
    """Read the body of a PROPFIND request (RFC 4918 section 9.1).

    A body declaring a document type is refused. Unknown elements are ignored, as WebDAV requires for its
    extensions (RFC 4918 section 17).
    """

    def deserialize(self, data: bytes) -> PropfindRequest:
        """
        Read the properties asked by a PROPFIND request.

        :param data: The request body, empty for all the properties
        :type data: bytes
        :raises RequestException: ERROR_DAV_XML_INVALID when the body is not a propfind element asking for
            allprop, propname or prop
        :return: The properties asked
        :rtype: PropfindRequest
        """
        if not data.strip():
            return PropfindRequest(kind=PropfindKind.ALLPROP)
        root: Element = DavXmlParser.parse(data)
        if root.tag != DAV_PROPFIND:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        for child in root:
            if child.tag == DAV_PROP:
                return PropfindRequest(kind=PropfindKind.PROP, props=tuple(prop.tag for prop in child))
            if child.tag == DAV_PROPNAME:
                return PropfindRequest(kind=PropfindKind.PROPNAME)
            if child.tag == DAV_ALLPROP:
                include: Element | None = root.find(DAV_INCLUDE)
                included: tuple[str, ...] = tuple(prop.tag for prop in include) if include is not None else ()
                return PropfindRequest(kind=PropfindKind.ALLPROP, props=included)
        raise RequestException(error=err.ERROR_DAV_XML_INVALID)
