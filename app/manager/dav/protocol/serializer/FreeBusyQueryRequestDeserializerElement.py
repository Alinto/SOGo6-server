from __future__ import annotations
from typing import TYPE_CHECKING

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_TIME_RANGE
from app.manager.dav.protocol.model.FreeBusyQueryRequest import FreeBusyQueryRequest
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import parse_ical_utc
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from datetime import datetime


class FreeBusyQueryRequestDeserializerElement(Deserializer[Element, FreeBusyQueryRequest]):
    """Read the element of a report free-busy-query (RFC 4791 section 9.11): exactly one time range, with one bound at
    least, each one a date with UTC time (RFC 4791 section 9.9). A range open on one side is read as such: whether it is
    served is not decided here.
    """

    def deserialize(self, data: Element) -> FreeBusyQueryRequest:
        """
        Read the time range.

        :param data: The free-busy-query element
        :type data: Element
        :raises RequestException: ERROR_DAV_XML_INVALID for a time range missing, repeated, without bound, with a bound
            that is not a date with UTC time, or an end not after the start
        :return: The report asked
        :rtype: FreeBusyQueryRequest
        """
        ranges: list[Element] = data.findall(CALDAV_TIME_RANGE)
        if len(ranges) != 1:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        bounds: tuple[str | None, str | None] = (ranges[0].get("start"), ranges[0].get("end"))
        if bounds[0] is None and bounds[1] is None:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        try:
            start: datetime | None = parse_ical_utc(bounds[0]) if bounds[0] is not None else None
            end: datetime | None = parse_ical_utc(bounds[1]) if bounds[1] is not None else None
        except ValueError as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
        if start is not None and end is not None and end <= start:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return FreeBusyQueryRequest(start=start, end=end)
