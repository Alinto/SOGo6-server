from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_OPAQUE, CALDAV_TRANSPARENT
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class DavScheduleTranspDeserializerElement(Deserializer[Element, DavScheduleTransp]):
    """Read the value of the schedule-calendar-transp property: one CALDAV:opaque or CALDAV:transparent element (RFC
    6638 section 9.1)."""

    def deserialize(self, data: Element) -> DavScheduleTransp:
        """Return the transparency the property holds.

        :raises RequestException: ERROR_DAV_PROPERTY_VALUE_INVALID for another value
        """
        values: list[str] = [child.tag for child in data]
        if values == [CALDAV_OPAQUE]:
            return DavScheduleTransp(opaque=True)
        if values == [CALDAV_TRANSPARENT]:
            return DavScheduleTransp(opaque=False)
        raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
