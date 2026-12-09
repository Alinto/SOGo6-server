from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass
from datetime import datetime

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.enums.DavComponent import DavComponent


@dataclass(frozen=True)
class CalendarFilter:
    """Filter of a calendar-query report (RFC 4791 section 9.7): the objects it selects.

    ``component`` is their type, None for any type. ``start`` and ``end`` are the time range they
    overlap, in UTC, each one None when the time range is open at this end; both None without time range.
    """

    component: DavComponent | None = None
    start: datetime | None = None
    end: datetime | None = None
