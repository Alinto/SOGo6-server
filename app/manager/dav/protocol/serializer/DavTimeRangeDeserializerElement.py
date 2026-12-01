from __future__ import annotations
from typing import TYPE_CHECKING

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import parse_iso
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from datetime import datetime


class DavTimeRangeDeserializerElement(Deserializer[Element, DavTimeRange]):
    """Read the time range of an expand element (RFC 4791 section 9.6.5)."""

    def deserialize(self, data: Element) -> DavTimeRange:
        """Return the time range.

        :raises RequestException: ERROR_DAV_XML_INVALID for a start or an end missing, not a date-time or out of the
            dates in UTC, or an end not after the start
        """
        try:
            start: datetime | None = parse_iso(data.get("start"))
            end: datetime | None = parse_iso(data.get("end"))
        except (ValueError, OverflowError) as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
        if start is None or end is None or end <= start:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return DavTimeRange(start=start, end=end)
