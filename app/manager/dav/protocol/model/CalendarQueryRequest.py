from __future__ import annotations

from dataclasses import dataclass

from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest


@dataclass(frozen=True)
class CalendarQueryRequest:
    """A calendar-query report (RFC 4791 section 7.8): the properties asked, as in a PROPFIND, for each object of the
    calendar its filter selects. ``expand`` is the one of a calendar-multiget. ``timezone`` is the iCalendar text of
    the time zone of the days without time zone (RFC 4791 section 9.8), as received, None for the one of the
    calendar."""

    propfind: PropfindRequest
    calendar_filter: CalendarFilter
    expand: DavTimeRange | None = None
    timezone: str | None = None
