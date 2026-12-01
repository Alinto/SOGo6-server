from __future__ import annotations
from typing import TYPE_CHECKING

from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_DATA,
    CALDAV_CALENDAR_MULTIGET,
    CALDAV_EXPAND,
    DAV_HREF,
    DAV_PROP,
)
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.serializer.DavTimeRangeDeserializerElement import DavTimeRangeDeserializerElement
from app.manager.dav.protocol.serializer.PropfindRequestDeserializerElement import PropfindRequestDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
    from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest


class CalendarMultigetRequestDeserializerXml(Deserializer[bytes, CalendarMultigetRequest]):
    """Read the body of a REPORT calendar-multiget (RFC 4791 section 7.9), the only report served.

    A body declaring a document type is refused. Unknown elements are ignored, as WebDAV requires for its
    extensions (RFC 4918 section 17). In calendar-data, only expand is read: the elements restricting the
    components or the properties are ignored, the whole object or its instances are answered.
    """

    def __init__(self) -> None:
        self._propfind_deserializer: PropfindRequestDeserializerElement = PropfindRequestDeserializerElement()
        self._time_range_deserializer: DavTimeRangeDeserializerElement = DavTimeRangeDeserializerElement()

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
        propfind: PropfindRequest = self._propfind_deserializer.deserialize(root)
        expand: DavTimeRange | None = self._expand(root)
        hrefs: list[str] = [
            CalendarMultigetRequestDeserializerXml._path(child.text or "") for child in root if child.tag == DAV_HREF
        ]
        if not hrefs:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return CalendarMultigetRequest(propfind=propfind, hrefs=tuple(hrefs), expand=expand)

    def _expand(self, root: Element) -> DavTimeRange | None:
        """Return the time range of the expand element of calendar-data, or None without expand: the one of the last
        prop, as the properties asked."""
        expand: DavTimeRange | None = None
        for prop in root.findall(DAV_PROP):
            element: Element | None = prop.find(f"{CALDAV_CALENDAR_DATA}/{CALDAV_EXPAND}")
            expand = self._time_range_deserializer.deserialize(element) if element is not None else None
        return expand

    @staticmethod
    def _path(href: str) -> str:
        """Return the path of an href, an absolute path or an absolute URI (RFC 4918 section 8.3), percent-decoded.

        :raises RequestException: ERROR_DAV_XML_INVALID for an href that is not a URI, as an IPv6 host not closed
        """
        try:
            return unquote(urlsplit(href.strip()).path)
        except ValueError as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
