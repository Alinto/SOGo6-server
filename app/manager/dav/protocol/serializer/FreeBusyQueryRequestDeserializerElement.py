from __future__ import annotations
from typing import TYPE_CHECKING

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import CALDAV_TIME_RANGE
from app.manager.dav.protocol.model.FreeBusyQueryRequest import FreeBusyQueryRequest
from app.manager.dav.protocol.serializer.DavTimeRangeDeserializerElement import DavTimeRangeDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange


class FreeBusyQueryRequestDeserializerElement(Deserializer[Element, FreeBusyQueryRequest]):
    """Read the element of a report free-busy-query (RFC 4791 section 9.11): exactly one time range, with one bound at
    least, each one a date with UTC time (RFC 4791 section 9.9). A range open on one side is read as such: whether it is
    served is not decided here.
    """

    def __init__(self) -> None:
        self._time_range_deserializer: DavTimeRangeDeserializerElement = DavTimeRangeDeserializerElement()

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
        time_range: DavTimeRange = self._time_range_deserializer.deserialize(ranges[0])
        return FreeBusyQueryRequest(start=time_range.start, end=time_range.end)
