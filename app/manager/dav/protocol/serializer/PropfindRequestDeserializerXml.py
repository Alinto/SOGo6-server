from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_ALLPROP, DAV_PROP, DAV_PROPFIND, DAV_PROPNAME
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.serializer.PropfindRequestDeserializerElement import PropfindRequestDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class PropfindRequestDeserializerXml(Deserializer[bytes, PropfindRequest]):
    """Read the body of a PROPFIND request (RFC 4918 section 9.1): parse it, then read its propfind element with
    PropfindRequestDeserializerElement.

    A body declaring a document type is refused. Unknown elements are ignored, as WebDAV requires for its
    extensions (RFC 4918 section 17).
    """

    # Elements of a propfind naming the properties asked, one of them required in a body
    _KINDS: frozenset[str] = frozenset({DAV_PROP, DAV_PROPNAME, DAV_ALLPROP})

    def __init__(self) -> None:
        self._element_deserializer: PropfindRequestDeserializerElement = PropfindRequestDeserializerElement()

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
        if root.tag != DAV_PROPFIND or not any(child.tag in self._KINDS for child in root):
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return self._element_deserializer.deserialize(root)
