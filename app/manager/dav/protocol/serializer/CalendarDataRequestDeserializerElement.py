from __future__ import annotations
from typing import TYPE_CHECKING

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_CALENDAR_DATA, CALDAV_EXPAND, DAV_PROP
from app.manager.dav.protocol.model.CalendarDataRequest import CalendarDataRequest
from app.manager.dav.protocol.serializer.DavTimeRangeDeserializerElement import DavTimeRangeDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange


class CalendarDataRequestDeserializerElement(Deserializer[Element, CalendarDataRequest]):
    """Read the calendar-data asked by a report (RFC 4791 section 9.6): only its expand element (section 9.6.5)."""

    def __init__(self) -> None:
        self._time_range_deserializer: DavTimeRangeDeserializerElement = DavTimeRangeDeserializerElement()

    def deserialize(self, data: Element) -> CalendarDataRequest:
        """Return the calendar-data asked by the element of the report: the one of its first prop, as the properties
        asked, without expand when none is asked.

        :raises RequestException: ERROR_DAV_XML_INVALID for a start or an end missing or that is not a date with UTC
            time, or an end not after the start
        """
        prop: Element | None = data.find(DAV_PROP)
        expand: Element | None = (
            prop.find(f"{CALDAV_CALENDAR_DATA.clark}/{CALDAV_EXPAND}") if prop is not None else None
        )
        return CalendarDataRequest(expand=self._time_range(expand) if expand is not None else None)

    def _time_range(self, expand: Element) -> DavTimeRange:
        """Return the time range of an expand element, which has both bounds."""
        time_range: DavTimeRange = self._time_range_deserializer.deserialize(expand)
        if time_range.start is None or time_range.end is None:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return time_range
