from __future__ import annotations
from typing import TYPE_CHECKING

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_MULTIGET,
    CALDAV_CALENDAR_QUERY,
    CALDAV_FREE_BUSY_QUERY,
    DAV_EXPAND_PROPERTY,
)
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.ExpandPropertyRequest import ExpandPropertyRequest
from app.manager.dav.protocol.model.FreeBusyQueryRequest import FreeBusyQueryRequest
from app.manager.dav.protocol.serializer.CalendarMultigetRequestDeserializerElement import (
    CalendarMultigetRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.CalendarQueryRequestDeserializerElement import (
    CalendarQueryRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.ExpandPropertyRequestDeserializerElement import (
    ExpandPropertyRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.FreeBusyQueryRequestDeserializerElement import (
    FreeBusyQueryRequestDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element


# Reports read by DavReportDeserializerXml
DavReportRequest = CalendarMultigetRequest | CalendarQueryRequest | FreeBusyQueryRequest | ExpandPropertyRequest


class DavReportDeserializerXml(Deserializer[bytes, DavReportRequest]):
    """Read the body of a REPORT, calendar-multiget, calendar-query or free-busy-query (RFC 4791 sections 7.8 to
    7.10), or expand-property (RFC 3253 section 3.8)."""

    def __init__(self) -> None:
        self._multiget_deserializer: CalendarMultigetRequestDeserializerElement = (
            CalendarMultigetRequestDeserializerElement()
        )
        self._query_deserializer: CalendarQueryRequestDeserializerElement = CalendarQueryRequestDeserializerElement()
        self._free_busy_deserializer: FreeBusyQueryRequestDeserializerElement = (
            FreeBusyQueryRequestDeserializerElement()
        )
        self._expand_deserializer: ExpandPropertyRequestDeserializerElement = ExpandPropertyRequestDeserializerElement()

    def deserialize(self, data: bytes) -> DavReportRequest:
        """Return the report asked.

        :raises RequestException: ERROR_DAV_XML_INVALID for a body that is not XML, ERROR_DAV_REPORT_NOT_SUPPORTED for
            another report, or the errors of the report asked
        """
        root: Element = DavXmlParser.parse(data)
        if root.tag == CALDAV_CALENDAR_MULTIGET:
            return self._multiget_deserializer.deserialize(root)
        if root.tag == CALDAV_CALENDAR_QUERY:
            return self._query_deserializer.deserialize(root)
        if root.tag == CALDAV_FREE_BUSY_QUERY:
            return self._free_busy_deserializer.deserialize(root)
        if root.tag == DAV_EXPAND_PROPERTY:
            return self._expand_deserializer.deserialize(root)
        raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
