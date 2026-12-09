from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_OPAQUE, CALDAV_TRANSPARENT
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.utils.serializer.Serializer import Serializer


class DavScheduleTranspSerializerElement(Serializer[DavScheduleTransp, list[Element]]):
    """Write the transparency of a calendar as the element of its schedule-calendar-transp property (RFC 6638 section
    9.1), the counterpart of DavScheduleTranspDeserializerElement."""

    def serialize(self, data: DavScheduleTransp) -> list[Element]:
        """Return the CALDAV:opaque or CALDAV:transparent element."""
        return [Element(CALDAV_OPAQUE if data.opaque else CALDAV_TRANSPARENT)]
