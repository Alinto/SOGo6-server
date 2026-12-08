from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange


@dataclass(frozen=True)
class CalendarDataRequest:
    """The calendar-data asked by a report (RFC 4791 section 9.6): the time range of its expand, None for the objects
    as stored."""

    expand: DavTimeRange | None = None
