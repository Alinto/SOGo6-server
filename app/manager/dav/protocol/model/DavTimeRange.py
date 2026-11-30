from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class DavTimeRange:
    """A time range of CalDAV, as the one of an expand element (RFC 4791 section 9.6.5): its start and its end, in
    UTC, the end after the start."""

    start: datetime
    end: datetime
