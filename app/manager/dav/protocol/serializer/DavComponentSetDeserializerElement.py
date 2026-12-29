from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_COMP
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class DavComponentSetDeserializerElement(Deserializer[Element, DavComponentSet]):
    """Read the value of the supported-calendar-component-set property a MKCALENDAR sets: its comp elements, each one
    naming a component by its name attribute (RFC 4791 section 5.2.3)."""

    def deserialize(self, data: Element) -> DavComponentSet:
        """Return the components the property names.

        :raises RequestException: ERROR_DAV_PROPERTY_VALUE_INVALID for no component, another element or an unknown
            component
        """
        components: list[DavComponent] = []
        for child in data:
            if child.tag != CALDAV_COMP:
                raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
            try:
                components.append(DavComponent(child.get("name", "").upper()))
            except ValueError as ex:
                raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID) from ex
        if not components:
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
        return DavComponentSet(components=tuple(components))
