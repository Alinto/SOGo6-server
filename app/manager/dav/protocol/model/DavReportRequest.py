from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavReportRequest:
    """Body of a REPORT request (RFC 3253 section 3.6): the report asked, one of the requests that extend this one,
    calendar-multiget, calendar-query, free-busy-query or expand-property."""
