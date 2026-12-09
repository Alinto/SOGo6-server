from __future__ import annotations

from dataclasses import dataclass

from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavReportRequest import DavReportRequest
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest


@dataclass(frozen=True)
class CalendarMultigetRequest(DavReportRequest):
    """A calendar-multiget report (RFC 4791 section 7.9): the properties asked, as in a PROPFIND, for each resource
    named by its href. ``hrefs`` holds them in the order of the request. ``expand`` is the time range of the expand
    element of calendar-data, None without: the objects are then answered whole."""

    propfind: PropfindRequest
    hrefs: tuple[DavHref, ...]
    expand: DavTimeRange | None = None
