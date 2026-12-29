from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_PROPERTYUPDATE, DAV_REMOVE, DAV_SET
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.ProppatchRequest import ProppatchRequest
from app.manager.dav.protocol.serializer.DavPropWriteDeserializerXml import DavPropWriteDeserializerXml
from app.utils import errors as err
from app.utils.exceptions import RequestException


class ProppatchRequestDeserializerXml(DavPropWriteDeserializerXml[ProppatchRequest]):
    """Read the body of a PROPPATCH request (RFC 4918 section 9.2).

    The instructions are applied in their order, the last one of a property winning: the request holds the properties
    set, with their value, and the ones removed. A value is read in its type, by the deserializer of its property, as
    a text otherwise. A body declaring a document type is refused. Unknown elements are ignored, as WebDAV requires for
    its extensions (RFC 4918 section 17).
    """

    def deserialize(self, data: bytes) -> ProppatchRequest:
        """
        Read the properties a PROPPATCH request sets and removes.

        :param data: The request body
        :type data: bytes
        :raises RequestException: ERROR_DAV_XML_INVALID when the body is not a propertyupdate element holding at least
            one property to set or remove, each set and remove holding a prop element
        :return: The properties set and removed, and the ones whose value is refused (see _value)
        :rtype: ProppatchRequest
        """
        root: Element = DavXmlParser.parse(data)
        if root.tag != DAV_PROPERTYUPDATE:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        values: dict[DavName, DavPropValue] = {}
        removed: set[DavName] = set()
        refused: dict[DavName, err.E] = {}
        for instruction, name, element in self._properties(root=root, instructions=(DAV_SET, DAV_REMOVE)):
            removed.discard(name)
            if instruction == DAV_SET:
                self._set(name=name, element=element, values=values, refused=refused)
            elif name not in refused:
                # Removed by its last instruction, as a value set, but not over a value refused
                values.pop(name, None)
                removed.add(name)
        if not (values or removed or refused):
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return ProppatchRequest(props=DavProps(values=values, removed=frozenset(removed)), refused=refused)
