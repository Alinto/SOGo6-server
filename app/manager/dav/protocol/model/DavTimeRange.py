from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class DavTimeRange:
    """A time range of CalDAV (RFC 4791 section 9.9): its start and its end, in UTC, the end after the start. A bound
    None is open; the one of an expand has both (section 9.6.5)."""

    start: datetime | None = None
    end: datetime | None = None
