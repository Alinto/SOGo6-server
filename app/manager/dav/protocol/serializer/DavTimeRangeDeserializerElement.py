from __future__ import annotations
from typing import TYPE_CHECKING

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import parse_ical_utc
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from datetime import datetime


class DavTimeRangeDeserializerElement(Deserializer[Element, DavTimeRange]):
    """Read the start and end attributes of a time-range element (RFC 4791 section 9.9), or of an expand element
    (section 9.6.5): one bound at least, each one a date with UTC time, the only form accepted."""

    def deserialize(self, data: Element) -> DavTimeRange:
        """Return the time range of the element, open on the side of a bound left out. Whether an open range is
        served is decided by the caller.

        :raises RequestException: ERROR_DAV_XML_INVALID for a time range without bound, a bound that is not a date
            with UTC time, or an end not after the start
        """
        try:
            start: datetime | None = self._bound(data.get("start"))
            end: datetime | None = self._bound(data.get("end"))
        except ValueError as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
        if (start is None and end is None) or (start is not None and end is not None and end <= start):
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return DavTimeRange(start=start, end=end)

    @staticmethod
    def _bound(value: str | None) -> datetime | None:
        """Return a bound, None for an attribute left out."""
        return parse_ical_utc(value) if value is not None else None
