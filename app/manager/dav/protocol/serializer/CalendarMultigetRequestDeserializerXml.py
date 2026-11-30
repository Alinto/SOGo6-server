from __future__ import annotations

from datetime import datetime
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_DATA,
    CALDAV_CALENDAR_MULTIGET,
    CALDAV_EXPAND,
    DAV_ALLPROP,
    DAV_HREF,
    DAV_PROP,
    DAV_PROPNAME,
)
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import parse_iso
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class CalendarMultigetRequestDeserializerXml(Deserializer[bytes, CalendarMultigetRequest]):
    """Read the body of a REPORT calendar-multiget (RFC 4791 section 7.9), the only report served.

    A body declaring a document type is refused. Unknown elements are ignored, as WebDAV requires for its
    extensions (RFC 4918 section 17). In calendar-data, only expand is read: the elements restricting the
    components or the properties are ignored, the whole object or its instances are answered.
    """

    def deserialize(self, data: bytes) -> CalendarMultigetRequest:
        """
        Read the properties asked and the paths of the resources.

        :param data: The request body
        :type data: bytes
        :raises RequestException: ERROR_DAV_REPORT_NOT_SUPPORTED for another report, ERROR_DAV_XML_INVALID for a
            body that is not XML, a calendar-multiget without href or with an href that is not a URI, or an expand
            without a valid time range
        :return: The report asked
        :rtype: CalendarMultigetRequest
        """
        root: Element = DavXmlParser.parse(data)
        if root.tag != CALDAV_CALENDAR_MULTIGET:
            raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
        # Without prop, propname nor allprop, the properties of an allprop are answered, as for a PROPFIND
        propfind: PropfindRequest = PropfindRequest(kind=PropfindKind.ALLPROP)
        expand: DavTimeRange | None = None
        hrefs: list[str] = []
        for child in root:
            if child.tag == DAV_PROP:
                propfind = PropfindRequest(kind=PropfindKind.PROP, props=tuple(prop.tag for prop in child))
                expand = CalendarMultigetRequestDeserializerXml._expand(child)
            elif child.tag == DAV_PROPNAME:
                propfind = PropfindRequest(kind=PropfindKind.PROPNAME)
            elif child.tag == DAV_ALLPROP:
                propfind = PropfindRequest(kind=PropfindKind.ALLPROP)
            elif child.tag == DAV_HREF:
                hrefs.append(CalendarMultigetRequestDeserializerXml._path(child.text or ""))
        if not hrefs:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return CalendarMultigetRequest(propfind=propfind, hrefs=tuple(hrefs), expand=expand)

    @staticmethod
    def _expand(prop: Element) -> DavTimeRange | None:
        """Return the time range of the expand element of calendar-data, or None without expand.

        :raises RequestException: ERROR_DAV_XML_INVALID for a start or an end missing, not a date-time or out of the
            dates in UTC, or an end not after the start
        """
        element: Element | None = prop.find(f"{CALDAV_CALENDAR_DATA}/{CALDAV_EXPAND}")
        if element is None:
            return None
        try:
            start: datetime | None = parse_iso(element.get("start"))
            end: datetime | None = parse_iso(element.get("end"))
        except (ValueError, OverflowError) as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
        if start is None or end is None or end <= start:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return DavTimeRange(start=start, end=end)

    @staticmethod
    def _path(href: str) -> str:
        """Return the path of an href, an absolute path or an absolute URI (RFC 4918 section 8.3), percent-decoded.

        :raises RequestException: ERROR_DAV_XML_INVALID for an href that is not a URI, as an IPv6 host not closed
        """
        try:
            return unquote(urlsplit(href.strip()).path)
        except ValueError as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
