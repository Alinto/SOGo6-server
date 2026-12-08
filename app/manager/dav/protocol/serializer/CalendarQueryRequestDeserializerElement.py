from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_FILTER, CALDAV_TIMEZONE
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.serializer.CalendarDataRequestDeserializerElement import (
    CalendarDataRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.CalendarFilterDeserializerElement import CalendarFilterDeserializerElement
from app.manager.dav.protocol.serializer.PropfindRequestDeserializerElement import PropfindRequestDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class CalendarQueryRequestDeserializerElement(Deserializer[Element, CalendarQueryRequest]):
    """Read the element of a report calendar-query (RFC 4791 section 9.5). Its time zone is kept as iCalendar text,
    which only the calendar module reads."""

    def __init__(self) -> None:
        self._propfind_deserializer: PropfindRequestDeserializerElement = PropfindRequestDeserializerElement()
        self._filter_deserializer: CalendarFilterDeserializerElement = CalendarFilterDeserializerElement()
        self._calendar_data_deserializer: CalendarDataRequestDeserializerElement = (
            CalendarDataRequestDeserializerElement()
        )

    def deserialize(self, data: Element) -> CalendarQueryRequest:
        """
        Read the properties asked, the filter, the expand element and the time zone.

        :param data: The calendar-query element
        :type data: Element
        :raises RequestException: ERROR_DAV_FILTER_INVALID or ERROR_DAV_FILTER_NOT_SUPPORTED for the filter, missing
            ones and several ones included, ERROR_DAV_XML_INVALID for an expand without a valid time range
        :return: The report asked
        :rtype: CalendarQueryRequest
        """
        filters: list[Element] = data.findall(CALDAV_FILTER)
        if len(filters) != 1:
            raise RequestException(error=err.ERROR_DAV_FILTER_INVALID)
        return CalendarQueryRequest(
            propfind=self._propfind_deserializer.deserialize(data),
            calendar_filter=self._filter_deserializer.deserialize(filters[0]),
            expand=self._calendar_data_deserializer.deserialize(data).expand,
            timezone=data.findtext(CALDAV_TIMEZONE),
        )
