from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET, DAV_RESOURCETYPE, DAV_SET
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.MkcolRequest import MkcolRequest
from app.manager.dav.protocol.serializer.DavComponentSetDeserializerElement import DavComponentSetDeserializerElement
from app.manager.dav.protocol.serializer.DavPropWriteDeserializerXml import DavPropWriteDeserializerXml
from app.manager.dav.protocol.serializer.DavResourceTypeDeserializerElement import DavResourceTypeDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException


class MkcolRequestDeserializerXml(DavPropWriteDeserializerXml[MkcolRequest]):
    """Read the body of a MKCALENDAR request (RFC 4791 section 5.3.1) or of an extended MKCOL request (RFC 5689 section
    3), ``root`` being the element of the method, mkcalendar or mkcol.

    The body is optional: without it, the collection has the ``resource_types`` of the method, and no property. Its set
    instructions are read as the ones of a PROPPATCH, the last one of a property winning; the resourcetype property
    gives the types of the collection, the supported-calendar-component-set property is read as well, set at the
    creation only. A body declaring a document type is refused. Unknown elements are ignored (RFC 4918 section 17).
    """

    def __init__(self, root: str, resource_types: frozenset[DavName]) -> None:
        super().__init__()
        self._root: str = root
        self._resource_types: frozenset[DavName] = resource_types
        self._resource_type_deserializer: DavResourceTypeDeserializerElement = DavResourceTypeDeserializerElement()
        self._value_deserializers[CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET] = DavComponentSetDeserializerElement()

    def deserialize(self, data: bytes) -> MkcolRequest:
        """
        Read the types and the properties of the collection a request creates.

        :param data: The request body, maybe empty
        :type data: bytes
        :raises RequestException: ERROR_DAV_XML_INVALID when the body is neither empty nor the element of the method,
            each set holding a prop element
        :return: The types and the properties set, and the ones whose value is refused (see _value)
        :rtype: MkcolRequest
        """
        if not data.strip():
            return MkcolRequest(resource_types=self._resource_types)
        root: Element = DavXmlParser.parse(data)
        if root.tag != self._root:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        resource_types: frozenset[DavName] = self._resource_types
        values: dict[DavName, DavPropValue] = {}
        refused: dict[DavName, err.E] = {}
        for _, name, element in self._properties(root=root, instructions=(DAV_SET,)):
            if name == DAV_RESOURCETYPE:
                resource_types = frozenset(self._resource_type_deserializer.deserialize(element).types)
            else:
                self._set(name=name, element=element, values=values, refused=refused)
        return MkcolRequest(resource_types=resource_types, props=DavProps(values=values), refused=refused)
