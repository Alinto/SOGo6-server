from __future__ import annotations
from typing import TYPE_CHECKING

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.serializer.CalendarDataRequestDeserializerElement import (
    CalendarDataRequestDeserializerElement,
)
from app.manager.dav.protocol.serializer.DavHrefsDeserializerElement import DavHrefsDeserializerElement
from app.manager.dav.protocol.serializer.PropfindRequestDeserializerElement import PropfindRequestDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavHref import DavHref
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
    from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest


class CalendarMultigetRequestDeserializerElement(Deserializer[Element, CalendarMultigetRequest]):
    """Read the element of a report calendar-multiget (RFC 4791 section 9.10).

    Unknown elements are ignored, as WebDAV requires for its extensions (RFC 4918 section 17). In calendar-data, only
    expand is read: the elements restricting the components or the properties are ignored, the whole object or its
    instances are answered.
    """

    def __init__(self) -> None:
        self._propfind_deserializer: PropfindRequestDeserializerElement = PropfindRequestDeserializerElement()
        self._calendar_data_deserializer: CalendarDataRequestDeserializerElement = (
            CalendarDataRequestDeserializerElement()
        )
        self._hrefs_deserializer: DavHrefsDeserializerElement = DavHrefsDeserializerElement()

    def deserialize(self, data: Element) -> CalendarMultigetRequest:
        """
        Read the properties asked and the paths of the resources.

        :param data: The calendar-multiget element
        :type data: Element
        :raises RequestException: ERROR_DAV_XML_INVALID for a calendar-multiget without href or with an href that is
            not a URI, or an expand without a valid time range, ERROR_DAV_REQUEST_TOO_LARGE for more than DAV_MAX_HREFS
            paths or DAV_MAX_PROPERTIES properties (see DavHrefsDeserializerElement, PropfindRequestDeserializerElement)
        :return: The report asked
        :rtype: CalendarMultigetRequest
        """
        propfind: PropfindRequest = self._propfind_deserializer.deserialize(data)
        expand: DavTimeRange | None = self._calendar_data_deserializer.deserialize(data).expand
        hrefs: tuple[DavHref, ...] = self._hrefs_deserializer.deserialize(data).hrefs
        if not hrefs:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return CalendarMultigetRequest(propfind=propfind, hrefs=hrefs, expand=expand)
