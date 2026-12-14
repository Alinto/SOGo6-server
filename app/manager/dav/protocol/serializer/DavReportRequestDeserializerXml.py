from __future__ import annotations
from typing import TYPE_CHECKING

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_MULTIGET,
    CALDAV_CALENDAR_QUERY,
    CALDAV_FREE_BUSY_QUERY,
    CARDDAV_ADDRESSBOOK_MULTIGET,
    CARDDAV_ADDRESSBOOK_QUERY,
    DAV_EXPAND_PROPERTY,
)
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavReportRequest import DavReportRequest
from app.manager.dav.protocol.serializer.AddressBookMultigetRequestDeserializerElement import (
    AddressBookMultigetRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.AddressBookQueryRequestDeserializerElement import (
    AddressBookQueryRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.CalendarMultigetRequestDeserializerElement import (
    CalendarMultigetRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.CalendarQueryRequestDeserializerElement import (
    CalendarQueryRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.DavNameDeserializerElement import DavNameDeserializerElement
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


class DavReportRequestDeserializerXml(Deserializer[bytes, DavReportRequest]):
    """Read the body of a REPORT, calendar-multiget, calendar-query or free-busy-query (RFC 4791 sections 7.8 to
    7.10), addressbook-multiget or addressbook-query (RFC 6352 sections 8.6 and 8.7), or expand-property (RFC 3253
    section 3.8)."""

    def __init__(self) -> None:
        self._multiget_deserializer: CalendarMultigetRequestDeserializerElement = (
            CalendarMultigetRequestDeserializerElement()
        )
        self._query_deserializer: CalendarQueryRequestDeserializerElement = CalendarQueryRequestDeserializerElement()
        self._free_busy_deserializer: FreeBusyQueryRequestDeserializerElement = (
            FreeBusyQueryRequestDeserializerElement()
        )
        self._expand_deserializer: ExpandPropertyRequestDeserializerElement = ExpandPropertyRequestDeserializerElement()
        self._addressbook_multiget_deserializer: AddressBookMultigetRequestDeserializerElement = (
            AddressBookMultigetRequestDeserializerElement()
        )
        self._addressbook_query_deserializer: AddressBookQueryRequestDeserializerElement = (
            AddressBookQueryRequestDeserializerElement()
        )
        self._name_deserializer: DavNameDeserializerElement = DavNameDeserializerElement()

    def deserialize(self, data: bytes) -> DavReportRequest:
        """Return the report asked.

        :raises RequestException: ERROR_DAV_XML_INVALID for a body that is not XML, ERROR_DAV_REPORT_NOT_SUPPORTED for
            another report, or the errors of the report asked
        """
        root: Element = DavXmlParser.parse(data)
        report: DavName = self._name_deserializer.deserialize(root)
        if report == CALDAV_CALENDAR_MULTIGET:
            return self._multiget_deserializer.deserialize(root)
        if report == CALDAV_CALENDAR_QUERY:
            return self._query_deserializer.deserialize(root)
        if report == CALDAV_FREE_BUSY_QUERY:
            return self._free_busy_deserializer.deserialize(root)
        if report == DAV_EXPAND_PROPERTY:
            return self._expand_deserializer.deserialize(root)
        if report == CARDDAV_ADDRESSBOOK_MULTIGET:
            return self._addressbook_multiget_deserializer.deserialize(root)
        if report == CARDDAV_ADDRESSBOOK_QUERY:
            return self._addressbook_query_deserializer.deserialize(root)
        raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
