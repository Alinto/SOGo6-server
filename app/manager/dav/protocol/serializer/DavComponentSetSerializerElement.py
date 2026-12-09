from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_COMP
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.utils.serializer.Serializer import Serializer


class DavComponentSetSerializerElement(Serializer[DavComponentSet, list[Element]]):
    """Write the components of a calendar as the comp elements of its supported-calendar-component-set property (RFC
    4791 section 5.2.3)."""

    def serialize(self, data: DavComponentSet) -> list[Element]:
        """Return one comp element per component, named by its name attribute."""
        return [Element(CALDAV_COMP, attrib={"name": component.value}) for component in data.components]
