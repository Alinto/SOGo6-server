from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_SCHEDULE_CALENDAR_TRANSP,
    DAV_PROP,
    DAV_PROPERTYUPDATE,
    DAV_REMOVE,
    DAV_SET,
)
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.ProppatchRequest import ProppatchRequest
from app.manager.dav.protocol.serializer.DavNameDeserializerElement import DavNameDeserializerElement
from app.manager.dav.protocol.serializer.DavScheduleTranspDeserializerElement import (
    DavScheduleTranspDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class ProppatchRequestDeserializerXml(Deserializer[bytes, ProppatchRequest]):
    """Read the body of a PROPPATCH request (RFC 4918 section 9.2).

    The instructions are applied in their order, the last one of a property winning: the request holds the properties
    set, with their value, and the ones removed. A value is read in its type, by the deserializer of its property, as
    a text otherwise. A body declaring a document type is refused. Unknown elements are ignored, as WebDAV requires for
    its extensions (RFC 4918 section 17).
    """

    def __init__(self) -> None:
        # Deserializers of the values that are not a text, by property
        self._name_deserializer: DavNameDeserializerElement = DavNameDeserializerElement()
        self._value_deserializers: dict[DavName, Deserializer[Element, DavScheduleTransp]] = {
            CALDAV_SCHEDULE_CALENDAR_TRANSP: DavScheduleTranspDeserializerElement(),
        }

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
        for instruction in root:
            if instruction.tag not in (DAV_SET, DAV_REMOVE):
                continue
            prop: Element | None = instruction.find(DAV_PROP)
            if prop is None:
                raise RequestException(error=err.ERROR_DAV_XML_INVALID)
            for element in prop:
                name: DavName = self._name_deserializer.deserialize(element)
                # The last instruction of a property wins, but over a value refused: the request fails anyway
                values.pop(name, None)
                removed.discard(name)
                if name in refused:
                    continue
                if instruction.tag == DAV_REMOVE:
                    removed.add(name)
                    continue
                try:
                    values[name] = self._value(name=name, element=element)
                except RequestException as ex:
                    refused[name] = ex.error
        if not (values or removed or refused):
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return ProppatchRequest(props=DavProps(values=values, removed=frozenset(removed)), refused=refused)

    def _value(self, name: DavName, element: Element) -> DavPropValue:
        """Return the value a property element holds, in its type.

        :raises RequestException: ERROR_DAV_PROPERTY_VALUE_INVALID for a value that is not one of its property, or for
            a text holding elements
        """
        deserializer: Deserializer[Element, DavScheduleTransp] | None = self._value_deserializers.get(name)
        if deserializer is not None:
            return deserializer.deserialize(element)
        if len(element):
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
        return DavText(value=element.text or "")
