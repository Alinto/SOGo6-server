from __future__ import annotations

from dataclasses import dataclass

from app.manager.dav.protocol.model.DavReportRequest import DavReportRequest
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest


@dataclass(frozen=True)
class DavQueryRequest(DavReportRequest):
    """A report selecting the resources of a collection by a filter, as calendar-query (RFC 4791 section 7.8): the
    properties asked, as in a PROPFIND, for each resource selected. The report of each protocol adds its filter."""

    propfind: PropfindRequest
