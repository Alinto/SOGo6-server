from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class CalendarFilter:
    """Filter of a calendar-query report (RFC 4791 section 9.7): the objects it selects.

    ``component`` is their type, as "VEVENT", None for any type. ``start`` and ``end`` are the time range they
    overlap, in UTC, each one None when the time range is open at this end; both None without time range.
    """

    component: str | None = None
    start: datetime | None = None
    end: datetime | None = None
