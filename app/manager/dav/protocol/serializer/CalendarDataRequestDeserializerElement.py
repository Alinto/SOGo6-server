from __future__ import annotations
from typing import TYPE_CHECKING

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_CALENDAR_DATA, CALDAV_EXPAND, DAV_PROP
from app.manager.dav.protocol.model.CalendarDataRequest import CalendarDataRequest
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import parse_iso
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from datetime import datetime


class CalendarDataRequestDeserializerElement(Deserializer[Element, CalendarDataRequest]):
    """Read the calendar-data asked by a report (RFC 4791 section 9.6): only its expand element (section 9.6.5)."""

    def deserialize(self, data: Element) -> CalendarDataRequest:
        """Return the calendar-data asked by the element of the report: the one of its first prop, as the properties
        asked, without expand when none is asked.

        :raises RequestException: ERROR_DAV_XML_INVALID for a start or an end missing, not a date-time or out of the
            dates in UTC, or an end not after the start
        """
        prop: Element | None = data.find(DAV_PROP)
        expand: Element | None = prop.find(f"{CALDAV_CALENDAR_DATA}/{CALDAV_EXPAND}") if prop is not None else None
        return CalendarDataRequest(expand=self._time_range(expand) if expand is not None else None)

    @staticmethod
    def _time_range(expand: Element) -> DavTimeRange:
        """Return the time range of an expand element."""
        try:
            start: datetime | None = parse_iso(expand.get("start"))
            end: datetime | None = parse_iso(expand.get("end"))
        except (ValueError, OverflowError) as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
        if start is None or end is None or end <= start:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return DavTimeRange(start=start, end=end)
