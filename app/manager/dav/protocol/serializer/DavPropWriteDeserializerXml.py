from __future__ import annotations

from abc import ABC
from typing import TYPE_CHECKING, TypeVar
from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_SCHEDULE_CALENDAR_TRANSP, DAV_PROP
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.serializer.DavNameDeserializerElement import DavNameDeserializerElement
from app.manager.dav.protocol.serializer.DavScheduleTranspDeserializerElement import (
    DavScheduleTranspDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from collections.abc import Iterator

T = TypeVar("T")
# Deserializer of the value of a property that is not a text
ValueDeserializer = Deserializer[Element, DavScheduleTransp] | Deserializer[Element, DavComponentSet]


class DavPropWriteDeserializerXml(Deserializer[bytes, T], ABC):
    """Base of the deserializers of the bodies writing properties, PROPPATCH (RFC 4918 section 9.2), MKCALENDAR
    (RFC 4791 section 5.3.1) and extended MKCOL (RFC 5689 section 3): the name of a property element and the value it
    holds, read in its type by the deserializer of its property, as a text otherwise, the last instruction of a property
    winning. A subclass adds the deserializers of the properties its body alone sets."""

    def __init__(self) -> None:
        self._name_deserializer: DavNameDeserializerElement = DavNameDeserializerElement()
        self._value_deserializers: dict[DavName, ValueDeserializer] = {
            CALDAV_SCHEDULE_CALENDAR_TRANSP: DavScheduleTranspDeserializerElement(),
        }

    def _properties(self, root: Element, instructions: tuple[str, ...]) -> Iterator[tuple[str, DavName, Element]]:
        """Yield, in their order, the property elements of the ``instructions`` of a body: the tag of their instruction,
        their name and the element. The other elements are ignored, as WebDAV requires for its extensions (RFC 4918
        section 17).

        :raises RequestException: ERROR_DAV_XML_INVALID for an instruction without its prop element
        """
        for instruction in root:
            if instruction.tag not in instructions:
                continue
            prop: Element | None = instruction.find(DAV_PROP)
            if prop is None:
                raise RequestException(error=err.ERROR_DAV_XML_INVALID)
            for element in prop:
                yield instruction.tag, self._name_deserializer.deserialize(element), element

    def _set(
        self, name: DavName, element: Element, values: dict[DavName, DavPropValue], refused: dict[DavName, err.E]
    ) -> None:
        """Keep in ``values`` the value a property element sets, in its type, or in ``refused`` the error of a value
        refused. The last instruction of a property wins, but over a value refused: the request fails anyway."""
        values.pop(name, None)
        if name in refused:
            return
        try:
            values[name] = self._value(name=name, element=element)
        except RequestException as ex:
            refused[name] = ex.error

    def _value(self, name: DavName, element: Element) -> DavPropValue:
        """Return the value a property element holds, in its type.

        :raises RequestException: ERROR_DAV_PROPERTY_VALUE_INVALID for a value that is not one of its property, or for
            a text holding elements
        """
        deserializer: ValueDeserializer | None = self._value_deserializers.get(name)
        if deserializer is not None:
            return deserializer.deserialize(element)
        if len(element):
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
        return DavText(value=element.text or "")
